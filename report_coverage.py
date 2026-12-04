"""Build the second newspaper page from four independently sourced beats."""
import gzip
import hashlib
import json
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from codex_bridge import EFFORT, MODEL, run_agent as _run_agent
from filing_research import ANNUAL
from report_evidence import ACCESSION, _allowed, _canonical_document, _json, _load_document
from report_methods import ROLES, SKILLS


SKILL = Path(__file__).parent / "skills" / "equity-diligence-spread" / "SKILL.md"
run_agent=partial(_run_agent,timeout=600)
BEATS = {
    "competition": ("경쟁사와 시장점유율", "A11", "S42", (
        r"competitors? (?:include|are|such as)|(?:principal|main|major|primary) competitors?|compete (?:with|against)|competition (?:includes|from)",
        r"market share|share of (?:the |global |worldwide )?market|share of .{0,60}(?:shipments|sales)|시장점유율|시장 점유율",
        r"substitute products?|alternative technolog|silicon photonics|substitution|대체재")),
    "dilution": ("발행주식과 희석 위험", "A14", "S43", (
        r"\bwarrants?\b|exercise price|신주인수권|워런트",
        r"convertible|conversion (?:rate|price)|exchangeable notes|전환사채|preferred stock",
        r"restricted stock units?|\bRSUs?\b|stock options?|outstanding and exercisable|unvested|미가득",
        r"shares (?:of (?:our )?common stock )?outstanding|issued and sold|public offering|at.the.market offering|outstanding shares|보통주")),
    "expansion": ("증설 비용·일정·생산능력", "A08", "S44", (
        r"expan(?:d|sion).{0,90}(?:capacit|manufactur|facilit|factory)|(?:factory|facility|capacity).{0,80}expan|new (?:plant|factory|manufacturing facilit)|증설",
        r"production capacity|nameplate|annual.{0,20}capacity|capacity.{0,40}(?:per month|per year|double)|생산능력",
        r"capital expenditures?|capital investment|construction in progress|construction costs?|총사업비",
        r"start of production|commence.{0,40}production|commercial operation|completion of construction|completed construction|expected to be completed|준공|완공")),
    "customers": ("고객 계약과 후속 공시", "A10", "S45", (
        r"(?:major|largest|significant|single|one|two|three|top ten|top 10) customers?|customers? (?:each )?(?:accounted for|represented)|customer concentration|고객 집중",
        r"supply agreement|purchase agreement|long.term agreement|customer.{0,40}(?:contract|orders?|deposit|commitment|advance)|agreement with.{0,100}customer|공급계약",
        r"(?:amend|terminat|cancel|extend).{0,60}(?:order|agreement|contract)|(?:contract|customer).{0,50}(?:booking|backlog|cancel|expir)|purchase order|subsequent events|후속사건")),
}
PATTERNS = {beat: [re.compile(p, re.I) for p in row[3]] for beat, row in BEATS.items()}
GAPS = {
    "competition": "검토 자료에서 직접 경쟁 제품과 대체재, 같은 기간·지역·판매 기준의 점유율을 함께 확인하기 어렵다.",
    "dilution": "검토 자료만으로는 모회사의 워런트·전환사채·주식보상 잔량과 결제 조건을 확인해 잠재 발행주식을 계산하기 어렵다.",
    "expansion": "개별 사업장의 투자비·확장 규모·준공 시점·완공 후 생산능력을 연결할 공시 수치가 부족하다.",
    "customers": "검토한 자료에서 최근 고객 계약의 상대와 확정 물량·대가를 특정하기 어렵다.",
}


def _clean(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def _close(evidence):
    if evidence.get("cutoff"):
        close = datetime.fromisoformat(evidence["cutoff"].replace("Z", "+00:00"))
        if close.utcoffset() is None:
            raise ValueError("심층면의 거래소 마감 시간대가 필요합니다.")
        return close
    from report_routes import session_close
    return session_close(evidence["as_of"])


def _eligible(row, close):
    url = row.get("url", "")
    try:
        parts = urlsplit(url)
        return parts.scheme == "https" and bool(parts.hostname) and not parts.username and not parts.password and _allowed(
            row.get("published") or row.get("date"), row.get("accepted_at"), close)
    except (ValueError, TypeError):
        return False


def _selected(filings):
    ordered = sorted(filings, key=lambda r: (r["date"], r.get("accepted_at") or "", r["accession"]), reverse=True)
    selected = {}
    for group in (ANNUAL, {"10-Q"}):
        # Retain the original when an amendment updates only a note or the cover.
        latest = next((r for r in ordered if r["form"] in group), None)
        if latest:
            selected[latest["accession"]] = latest
        amendment = next((r for r in ordered if r["form"].endswith("/A") and r["form"][:-2] in group
                          and (not latest or r["date"] >= latest["date"])), None)
        if amendment:
            selected[amendment["accession"]] = amendment
    events = [r for r in ordered if r["form"].removesuffix("/A") in {"8-K", "6-K"}]
    agreements = [r for r in events if re.search(r"1\.01|1\.02|3\.02|agreement|contract", str(r.get("items"))+" "+str(r.get("description")), re.I)]
    offers = [r for r in ordered if re.match(r"424B|[SF]-(?:1|3)(?:$|ASR|MEF|/A)", r["form"])]
    for r in events[:4] + agreements[:2] + offers[:2]:
        selected[r["accession"]] = r
    return list(selected.values())


def _passages(record, blocks):
    """Select distinct subjects in each filing; keep adjacent headers/rows of quantitative tables."""
    blocks = [_clean(v) for v in blocks]
    for beat, patterns in PATTERNS.items():
        seen = set()
        for rule, pattern in enumerate(patterns):
            candidates = []
            for i, text in enumerate(blocks):
                match = pattern.search(text)
                if not match:
                    continue
                score = 2 * bool(re.search(r"\d[\d,.]*\s*(?:%|million|billion|shares|per\b)|\$\s*\d", text, re.I))
                score += min(3, sum(bool(p.search(text)) for p in patterns))
                score -= 3 * bool(re.search(r"might|may adversely|could adversely|may be required|table of contents", text, re.I))
                candidates.append((score, -i, match.start()))
            for score, neg_i, position in sorted(candidates, reverse=True)[:3]:
                i = -neg_i
                if i in seen:
                    continue
                seen.add(i)
                start = max(0, position-250)
                if start:
                    start = blocks[i].rfind(" ", 0, start)+1
                if len(blocks[i]) < 360:
                    text = "\n".join(blocks[max(0, i-3):i+7])
                    # Preserve the matched line even when a prior paragraph is exceptionally long.
                    if len(text) > 1700:
                        text = "\n".join([blocks[i-1][-200:] if i else "", blocks[i], *blocks[i+1:i+6]])[:1700]
                else:
                    text = blocks[i][start:start+1600]
                yield beat, rule, score, dict(title=record["form"], url=record["url"], published=record["date"],
                    locator=f"원문 단락 {i+1} 부근", text=text)


def _peer_sources(data, cik):
    """Both issuers' original texts, with a filing date from that exact document."""
    path = data / "filing_research.sqlite3"
    if not path.is_file():
        return []
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=4) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"screened_peers", "filings"} <= tables:
            return []
        peers = db.execute("SELECT ticker,other_ticker,cik,peer_cik,url,quote,other_url,other_quote FROM screened_peers "
                           "WHERE cik=? ORDER BY score DESC,other_ticker LIMIT 5", (cik,)).fetchall()
        result = []
        for issuer, peer, issuer_cik, peer_cik, url, quote, other_url, other_quote in peers:
            for symbol, company, link, passage in ((issuer, issuer_cik, url, quote), (peer, peer_cik, other_url, other_quote)):
                meta = db.execute("SELECT form,filed FROM filings WHERE cik=? AND url=? LIMIT 1", (company, link)).fetchone()
                if meta and _clean(passage):
                    result.append(dict(title=f"{symbol} {meta[0]}", published=meta[1], url=link, text=passage,
                                       locator="사업 · 제품 비교 원문", topics=["competition"]))
        return result


MARKET_PUBLISHERS = {"yolegroup.com", "sia-online.org", "semi.org", "wsts.org", "seia.org", "iea.org",
                     "idc.com", "gartner.com", "trendforce.com", "counterpointresearch.com", "canalys.com",
                     "oica.net", "ec.europa.eu", "ecb.europa.eu", "esma.europa.eu", "acea.auto",
                     "finra.org", "nasdaq.com", "nyse.com", "jpx.co.jp", "hkex.com.hk", "twse.com.tw",
                     "krx.co.kr", "itri.org.tw", "imf.org", "worldbank.org", "oecd.org", "bis.org",
                     "gsma.com", "iata.org", "gwec.net", "usgs.gov"}
GOVERNMENT_DOMAINS = (".gov", ".go.jp", ".go.kr", ".gov.tw", ".gov.uk", ".gov.au", ".gc.ca")


def _publisher_url(url):
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        return (parts.scheme == "https" and parts.port in {None, 443} and not parts.username and not parts.password
                and (host.endswith(GOVERNMENT_DOMAINS) or any(host == d or host.endswith("."+d) for d in MARKET_PUBLISHERS)))
    except (ValueError, TypeError):
        return False


def _publication_date(soup):
    for meta in soup.find_all("meta"):
        prop = (meta.get("property") or meta.get("name") or meta.get("itemprop") or "").lower()
        if prop in {"article:published_time", "datepublished", "dcterms.issued", "dc.date.issued", "citation_publication_date"}:
            stamp = meta.get("content", "").strip().replace("/", "-")
            if re.match(r"^\d{4}-\d\d-\d\d", stamp):
                return stamp[:10], stamp if "T" in stamp else ""
    for script in soup.select('script[type="application/ld+json"]'):
        match = re.search(r'"datePublished"\s*:\s*"(\d{4}-\d\d-\d\d)([^"]*)"', script.get_text())
        if match:
            return match[1], match[1]+match[2] if "T" in match[2] else ""
    return "", ""


def _market_sources(item, close, runtime):
    """Search for original market data and accept only a dated webpage containing the proposed quotation."""
    from bs4 import BeautifulSoup
    from market_data import _atomic, _get
    cik = str(item.get("cik", ""))
    path = runtime/"report_sources"/f"market-originals-v1-{cik}-{close.date()}.json"
    if path.is_file():
        return _json(path)
    brief = ("회사의 핵심 제품과 그 직접 경쟁사의 시장점유율을 보여주는 기간·지역·측정기준이 있는 공개 자료를 실시간 검색하세요. "
             "조사기관·협회·정부가 직접 발행한 자료를 우선합니다. 재인용 기사, 유료표의 추측, 날짜 없는 홈페이지는 제외. "
             "다음 출판사 또는 미국·일본·한국·대만·영국·호주·캐나다 정부기관의 HTML 원문에서 회사명과 실제 수치가 표시된 연속 원문을 정확하게 복사. "
             '최대 두 건. 형태 {"sources":[{"url":"https://...","quote":"...","title":"..."}]}. '
             "검증 가능한 수치를 찾지 못하면 빈 배열. 허용 출판사 "+", ".join(sorted(MARKET_PUBLISHERS))
             +"\n조사대상 "+str(item.get("name") or item.get("ticker"))+" ("+str(item.get("ticker"))+"). 기준일 "+str(close.date()))
    answer = run_agent("제품별 시장통계 원문 조사", brief, live=True)
    records = []
    proposals = answer.get("sources")
    for source in proposals[:2] if isinstance(proposals, list) else []:
        if not isinstance(source, dict):
            continue
        url = source.get("url") or ""
        quote = _clean(source.get("quote"))
        if not _publisher_url(url) or len(quote) < 24 or len(quote) > 1800:
            continue
        try:
            raw = _get(url)
            if len(raw) > 6*1024*1024:
                continue
            html = BeautifulSoup(raw, "lxml")
            day, stamp = _publication_date(html)
            if not _allowed(day, stamp or None, close) and not _allowed(day, None, close):
                continue
            if quote not in _clean(html.get_text(" ", strip=True)):
                continue
            records.append(dict(title=_clean(html.title.get_text()) if html.title else urlsplit(url).hostname,
                                published=day, accepted_at=stamp if _allowed(day, stamp, close) else "", url=url,
                                text=quote, locator="시장통계 원문", topics=["competition"]))
        except (OSError, RuntimeError, ValueError):
            continue
    if records:
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic(path, json.dumps(records, ensure_ascii=False).encode())
    return records


def _exhibits(record, links, data, runtime, budget):
    # Releases often carry the only substantive disclosures in a current report.
    from market_data import _atomic, _get
    from tools.collect_research_filings import _blocks
    folder = data.parent/".cache"/"filing-research"/"texts"
    acc = record["accession"]
    candidates = list(links) + list(_json(folder/(acc+".exhibits.json.gz")) or [])
    origin = record["url"].rsplit("/", 1)[0]
    seen = set()
    for link in candidates:
        target = link.get("url") if isinstance(link, dict) else ""
        label = _clean(link.get("label") or link.get("title")) if isinstance(link, dict) else ""
        if not target or target in seen or target.rsplit("/", 1)[0] != origin:
            continue
        name = target[len(origin)+1:]
        if not re.fullmatch(r"[a-z0-9_.%+-]+\.html?", name, re.I) or not re.search(
            r"(?:ex|exhibit)[-_ ]?(?:10|99)|(?:supply|purchase|sales|underwriting) agreement|press release|earnings", name+" "+label, re.I):
            continue
        seen.add(target)
        if len(seen) > 3:
            break
        digest = hashlib.sha256(target.encode()).hexdigest()[:14]
        leaf = acc+".exhibit."+digest+".json.gz"
        cached = next((p for p in (folder/leaf, runtime/"report_sources"/leaf) if p.is_file()), None)
        if cached:
            blocks = _json(cached)
        elif budget[0] > 0:
            budget[0] -= 1
            raw = _get(target)
            blocks = _blocks(raw) if len(raw) < 12*1024*1024 else []
            if blocks:
                path = runtime/"report_sources"/leaf
                path.parent.mkdir(parents=True, exist_ok=True)
                _atomic(path, gzip.compress(json.dumps(blocks, ensure_ascii=False).encode()))
        else:
            continue
        yield {**record, "form": record["form"]+" · "+(label[:65] or name), "url": target}, blocks


def _excerpts(item, evidence, data_dir, runtime_dir):
    close = _close(evidence)
    buckets = {beat: [] for beat in BEATS}
    filings = [r for r in evidence.get("filings", []) if _eligible(r, close) and ACCESSION.fullmatch(r.get("accession", ""))
               and _canonical_document(r["url"], item.get("cik"), r["accession"])]
    examined = []
    originals = {}
    curated = [s for s in evidence.get("coverage_sources", []) if isinstance(s, dict)]
    if data_dir and runtime_dir and str(item.get("cik") or "").isdigit():
        data, runtime = Path(data_dir), Path(runtime_dir)
        fetch_budget = 4
        exhibit_budget = [2]
        # Older agreements explicitly cited in the research packet can still govern today's deliveries.
        linked = {s["url"].split("#",1)[0] for s in curated if _eligible(s,close)}
        selected = {r["accession"]:r for r in filings if r["url"] in linked}
        selected.update((r["accession"],r) for r in _selected(filings))
        for r in selected.values():
            acc = r["accession"]
            cached = any(path.is_file() for path in (
                data.parent/".cache"/"filing-research"/"texts"/(acc+".json.gz"), runtime/"report_sources"/(acc+".json.gz")))
            fetch = not cached and fetch_budget > 0
            fetch_budget -= int(fetch)
            try:
                blocks, links = _load_document(r, data, runtime, fetch)
            except (OSError, RuntimeError, ValueError):
                blocks, links = [], []
            examined.append(dict(form=r["form"], date=r["date"], url=r["url"], available=bool(blocks)))
            if blocks:
                originals[r["url"]] = blocks
                for beat, rule, score, source in _passages(r, blocks):
                    # Sort within a subject first; round-robin below keeps warrants from crowding out options.
                    buckets[beat].append((rule, 2, source["published"], score, source))
            if r["form"].removesuffix("/A") in {"8-K", "6-K", "40-F"}:
                try:
                    for exhibit, pages in _exhibits(r, links, data, runtime, exhibit_budget):
                        examined.append(dict(form=exhibit["form"], date=r["date"], url=exhibit["url"], available=bool(pages)))
                        if pages:
                            originals[exhibit["url"]] = pages
                        for beat, rule, score, source in _passages(exhibit, pages):
                            buckets[beat].append((rule, 2, source["published"], score, source))
                except (OSError, RuntimeError, ValueError):
                    continue
        for source in _peer_sources(data, str(item["cik"])):
            if _eligible(source, close):
                buckets["competition"].append((-1, 3, source["published"], 0, source))
        if not any(_eligible(s, close) and "competition" in (s.get("topics") or []) for s in curated):
            for source in _market_sources(item, close, runtime):
                buckets["competition"].append((1, 4, source["published"], 0, source))

    for curated_flag, sources in ((False, evidence.get("sources", [])), (True, curated)):
        for s in sources:
            if not isinstance(s, dict) or not _eligible(s, close) or not _clean(s.get("text")) or s.get("category") == "XBRL":
                continue
            for beat, patterns in PATTERNS.items():
                marked = beat in (s.get("topics") or [])
                if curated_flag and s.get("topics") and not marked:
                    continue
                matches = [i for i, p in enumerate(patterns) if p.search(s["text"])]
                if matches or marked:
                    buckets[beat].append((matches[0] if matches else -1, 4 if curated_flag else 1,
                                          s["published"], len(matches), s))

    by_beat = {}
    for beat, entries in buckets.items():
        ordered = sorted(entries, key=lambda e: (e[1], e[2], e[3]), reverse=True)
        # Reserve room for both curated extracts and other, potentially contradictory filings.
        ranked = [e for e in ordered if e[1] == 4][:16] + [e for e in ordered if e[1] == 3][:4]
        regular = [e for e in ordered if e[1] < 3]
        # A long quarterly note can fill every keyword slot; explicitly retain the newest relevant exhibits/events.
        news = [e for e in regular if e[4].get("title", "").startswith(("8-K", "6-K", "424B"))]
        event_docs = {}
        for entry in sorted(news, key=lambda e:(e[2], e[3]), reverse=True):
            event_docs.setdefault(entry[4]["url"], entry)
        ranked.extend(list(event_docs.values())[:4])
        for depth in range(4):
            for rule in range(len(PATTERNS[beat])):
                ranked.extend([e for e in regular if e[0] == rule][depth:depth+1])
        seen, cards = set(), {}
        for _, _, _, _, source in ranked:
            text = _clean(source["text"])[:2200]
            key = (source["url"], text)
            if key in seen:
                continue
            seen.add(key)
            sid = f"{beat[:3]}{len(cards)+1}"
            cards[sid] = dict(id=sid, title=_clean(source.get("title")) or "공시",
                published=source["published"], url=source["url"], locator=_clean(source.get("locator") or source.get("section")),
                text=text)
            if source.get("quote") and _clean(source["quote"]) != text:
                card = cards[sid]
                card["kind"] = "대조한 원자료의 한국어 전사·해석"
                card["original_quote"] = _clean(source["quote"])
                # Locate the original words and neighboring figures in a downloaded filing when available.
                blocks = originals.get(source["url"].split("#",1)[0], [])
                for anchor in card["original_quote"].split(" / "):
                    if len(anchor) < 15:
                        continue
                    pos = next(((i, block) for i, block in enumerate(blocks) if anchor.lower() in block.lower()), None)
                    if pos:
                        i, block = pos
                        offset = block.lower().find(anchor.lower())
                        context = block[max(0,offset-390):offset+len(anchor)+650]
                        if len(context) < 950:
                            preceding = blocks[i-1][-300:] if i else ""
                            context = " ".join([preceding, context, *blocks[i+1:i+4]])
                        card["original_context"] = _clean(context)[:1450]
                        break
        by_beat[beat] = cards
    return by_beat, examined


def _proofs(row, cards):
    result = []
    for proof in row.get("proof", []) if isinstance(row.get("proof"), list) else []:
        if not isinstance(proof, dict):
            continue
        key, quote = str(proof.get("id", "")), _clean(proof.get("quote"))
        if key in cards and len(quote) >= 12:
            card = cards[key]
            if quote in card.get("original_quote","") or quote in card.get("original_context",""):
                result.append({"id": key, "quote": quote, "kind":"원문 발췌"})
            elif quote in _clean(card["text"]):
                result.append({"id": key, "quote": quote, "kind":card.get("kind", "원문 발췌")})
    return result


def _percentages(text):
    from decimal import Decimal
    pattern = r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:%|％|percent\b|per cent\b|퍼센트)"
    return {Decimal(n) for n in re.findall(pattern, text, re.I)}


def _claims(value, cards):
    """A sentence and each table row must travel with matching original text."""
    result = []
    for row in value if isinstance(value, list) else []:
        if not isinstance(row, dict):
            continue
        text, label = _clean(row.get("text")), _clean(row.get("label"))
        proofs = _proofs(row, cards)
        # Ratios printed in prose must appear in the cited text, never just in a nearby filing.
        support = " ".join(p["quote"] for p in proofs)
        if (text and proofs and len(proofs) == len(row["proof"]) and _percentages(text) <= _percentages(support)
                and not re.search(r"https?://|\[(?:com|dil|exp|cus)\d+\]", text)):
            result.append(dict(label=label, text=text, proof=proofs))
    return result


def _checked_rows(rows, cards):
    good, bad = [], []
    for row in rows:
        checked = _claims([row], cards)
        if checked:
            good.extend(checked)
        else:
            bad.append(row)
    return good, bad


def _merge_claims(existing, additions):
    seen = {r["text"] for r in existing}
    for row in additions:
        if row["text"] not in seen:
            existing.append(row)
            seen.add(row["text"])
    return existing


def _candidates(beat, cards):
    """Follow up concrete disclosures, including contracts with parties in ordinary SEC prose."""
    result, seen = [], set()
    for key, card in cards.items():
        title, text = card["title"], card["text"]
        if beat == "customers":
            commercial = r"capacity reservation|development and supply|suppl(?:y|ier) agreement|purchase and sale|sales agreement|purchase commitment|생산능력 예약계약|공급.{0,6}계약|구매.{0,6}계약"
            named_deal = (re.search(commercial, title, re.I) or (
                re.search(commercial, text, re.I) and re.search(
                    r"(?:agreement|contract|arrangement).{0,50}\bwith\s+(?:[A-Z][\w.-]+)|"
                    r"\b[A-Z][\w.&-]+(?: [A-Z][\w.&-]+){0,3}\s+(?:entered into|has agreed to|signed)|"
                    r"[A-Z][A-Za-z-]+(?: [A-Z][A-Za-z-]+){0,2}(?:가|와|의|는|과)\s", text)))
            if not named_deal:
                continue
            if re.search(r"employment agreement|equity distribution|underwriting agreement|주관사|보통주 매수 계약", title, re.I):
                continue
        elif not (re.search(r"\d", text) and (
                (beat == "competition" and re.search(r"market share|share of.{0,40}market|시장점유율|점유율|생산능력에서", text, re.I))
                or (beat == "dilution" and re.search(r"options exercisable|restricted stock units|conversion price|warrants outstanding|미가득|전환가|워런트", text, re.I))
                or (beat == "expansion" and re.search(r"production capacity|capacity expansion|완공|준공|증설|생산능력", text, re.I)))):
            continue
        # Different contracts can be described in separate notes of the very same filing.
        signature = (card["url"], title) if card.get("kind") else (card["url"], text[:170])
        if signature in seen:
            continue
        seen.add(signature)
        result.append(key)
        if len(result) >= (8 if beat == "customers" else 3):
            break
    return result


def _cited(claims):
    return {p["id"] for row in claims for p in row["proof"]}


def _party_hints(card):
    # Prefer a named counterparty after "with"; the company signing a sales deal is usually the issuer itself.
    title, text = card["title"], card["text"]
    english = r"[A-Z][A-Za-z.&'-]{1,}(?: [A-Z][A-Za-z.&'-]{1,}){0,2}"
    aliases = re.findall(r"(?i:agreement|contract|arrangement).{0,50}?\bwith\s+("+english+r")", text)
    aliases += re.findall(r"("+english+r")(?:가|의|와|과)\s+(?=\d|초기|계약|장기)", text)
    korean = r"(?:^|·)\s*([가-힣]{2,}(?: [가-힣]{2,})?)\s+(?=생산능력|\d+(?:년|인치)|개발[·/]|공급\s?계약)"
    aliases += re.findall(korean, title)
    words = {w.casefold() for alias in aliases for w in [alias, *alias.split()]}
    return {w for w in words if w not in {"the", "inc", "ltd", "corp", "llc", "operations", "고객", "공급",
                                           "개발", "기업", "계약", "서명", "생산능력", "회사", "기판"}}


def _covered(beat, claims, cards, candidates):
    cited = _cited(claims)
    if beat != "customers":
        return cited
    for key in set(candidates) & cited:
        hints = _party_hints(cards[key])
        if hints and not any(any(h in (row["label"]+" "+row["text"]).casefold() for h in hints)
                             for row in claims if key in _cited([row])):
            cited.remove(key)
    return cited


def _rejects(rows, pending, cards, kept):
    allowed = {"duplicate", "not_relevant", "superseded", "unverified"}
    result = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        key, reason = str(row.get("id") or ""), _clean(row.get("reason"))
        code = row.get("code")
        if key not in pending or code not in allowed or len(reason) < 8:
            continue
        proof = _proofs(row, cards)
        if code == "duplicate":
            related = row.get("related_source_id")
            if related not in _cited(kept) or related == key:
                continue
            hints = _party_hints(cards[key])
            if hints and not any(any(name in (r["label"]+" "+r["text"]).casefold() for name in hints)
                                 for r in kept if related in _cited([r])):
                continue
            result[key] = dict(code=code, reason=reason, related_source_id=related)
        elif proof and (code != "superseded" or any(cards[p["id"]]["published"] >= cards[key]["published"] for p in proof)):
            result[key] = dict(code=code, reason=reason, proof=proof)
    return result


def _approved_indices(selection, drafts):
    ids = selection if isinstance(selection, list) else []
    return [r for i,r in enumerate(drafts,1) if any(type(n) is int and i == n for n in ids)]


REVIEW_FORMAT = ('{"approved_indices":[1],"claims":[],"excluded_sources":[{"id":"카드 ID",'
                 '"code":"duplicate|not_relevant|superseded|unverified","reason":"거래별 구체적 제외 사유",'
                 '"related_source_id":"중복일 때 해당 거래를 다룬 채택 행의 카드 ID",'
                 '"proof":[{"id":"중복 이외에는 제외 판정 근거 카드 ID","quote":"해당 카드의 연속 원문"}]}]}')


SCHEMA = """{"claims":[{"label":"","text":"리드 문장","proof":[{"id":"원문 카드 ID","quote":"해당 카드의 연속 원문 그대로"}]},
{"label":"구체적인 행 이름","text":"서로 보완하는 수치와 조건","proof":[{"id":"카드 ID","quote":"원문 그대로"}]}]}"""


def _write_topic(beat, cards, brief):
    if not cards:
        return []
    targets = _candidates(beat, cards)
    title, role, skill, _ = BEATS[beat]
    task = (f"{brief}\n담당 지면은 {title}. 전문 취재 기준은 {SKILLS[skill]['procedure']}\n"
            "다른 주제는 생략. 한글로 읽히는 첫 문단과 짧은 비교행 2~4개로 가장 중요한 사실·수치·날짜와 미확인 조건을 담는다. "
            "특정 사건은 날짜순, 실명과 계약 규모 우선. 같은 주체라도 제품·지역·기간이 다른 시장점유율은 표시 기준을 함께 적는다. "
            "증설은 비용/규모/완공일/완공 시 능력, 희석은 증권별 잔량/미공개와 자금조달 단계, 고객은 복수 고객을 각각 적는다. "
            "근거에서 못 찾은 항목은 해당 조사자료의 범위 안에서만 명시한다. 총 230~350자 내외. "
            "모든 문장·행의 숫자, 주체, 시점, 계약상 지위를 뒷받침하는 원문을 proof에 연속 부분문자열로 담는다. "
            "한 주장에 여러 원문이 필요하면 모두 넣는다. 원문은 축약 기호나 번역 없이 그대로 쓴다. "
            "한국어 전사 카드는 original_quote와 original_context가 원문이며, 그림 로고나 표의 제품·수치는 검증된 전사를 별도 근거로 함께 인용할 수 있다. "
            "구체적인 공시 후보 "+", ".join(targets)+"를 먼저 취재한다. 고객이 실명이면 기사에 상대 이름·거래 날짜·무엇을 "
            "약정했는지 적고 각 계약 카드를 proof로 연결한다. 한 카드에 여러 거래처가 있으면 각각 이름을 적는다. "
            "주장할 사실이 없을 때만 빈 claims 목록. 스키마 "+SCHEMA+"\n원문 "+json.dumps(list(cards.values()), ensure_ascii=False))
    answer = run_agent(ROLES[role]["name"]+" 심층 취재", task, live=False)
    proposed = answer.get("claims")
    if not isinstance(proposed, list):
        raise RuntimeError(title+"의 취재 결과를 읽을 수 없습니다.")
    result, bad = _checked_rows(proposed, cards)
    missing = [k for k in targets if k not in _covered(beat, result, cards, targets)]
    if bad or missing:
        retry = run_agent(ROLES[role]["name"]+" 원문 인용 교정", task+"\n기존 검증 통과 문장은 유지한다. 아래 탈락한 행과 "
                          "미반영 핵심 카드만 보강할 것. 표의 각 실제 계약 상대·증권·증설 사례를 추상적 총계로 대체하지 않는다. "
                          "card ID에 해당하는 연속 인용을 복사한다. 이미 통과한 내용을 재출력하지 않는다.\n"
                          +json.dumps({"failed_rows":bad, "uncovered_source_ids":missing,
                                       "kept_text":[r["text"] for r in result]}, ensure_ascii=False), live=False)
        _merge_claims(result, _claims(retry.get("claims"), cards))
    return result


def _topic_draft(beat, cards, brief, checkpoint_dir, prior_dir=None):
    if checkpoint_dir is None:
        return _write_topic(beat,cards,brief)
    from market_data import _atomic
    _, role, skill, _ = BEATS[beat]
    inputs = [MODEL, EFFORT, beat, ROLES[role]["name"], SKILLS[skill]["procedure"], brief, list(cards.items())]
    receipt = hashlib.sha256(Path(__file__).read_bytes() + json.dumps(inputs, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    path = Path(checkpoint_dir) / f"topic-{beat}.json"
    candidates = [path]
    if prior_dir is not None:
        candidates.append(Path(prior_dir) / path.name)
    for candidate in candidates:
        try:
            raw = candidate.read_bytes()
            cached = json.loads(raw)
        except (FileNotFoundError, ValueError):
            continue
        if isinstance(cached,dict) and cached.get("receipt")==receipt and isinstance(cached.get("claims"),list):
            if candidate != path:
                _atomic(path, raw)
            return cached["claims"]
    claims=_write_topic(beat,cards,brief)
    _atomic(path,json.dumps(dict(receipt=receipt,claims=claims),ensure_ascii=False).encode())
    return claims


def prepare_coverage(item, evidence, *, data_dir=None, runtime_dir=None, revision=None, checkpoint_dir=None, prior_dir=None):
    """Return four publishable sections plus a source/quote audit for the job sidecar."""
    by_beat, examined = _excerpts(item, evidence, data_dir, runtime_dir)
    brief = (SKILL.read_text(encoding="utf-8") + "\n회사 " + str(item.get("name") or item.get("ticker"))
             + " ("+str(item.get("ticker", ""))+"). 조사 마감 "+_close(evidence).isoformat())
    if revision:
        brief += "\n인쇄 교정 요청 "+str(revision)[:1200]
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = {beat: pool.submit(_topic_draft, beat, cards, brief, checkpoint_dir, prior_dir)
                   for beat, cards in by_beat.items()}
        drafts = {beat: future.result() for beat, future in pending.items()}
    review_input = {}
    for beat, claims in drafts.items():
        candidates = _candidates(beat, by_beat[beat])
        if claims or candidates:
            cited = _cited(claims) | set(candidates)
            followups = [k for k,c in by_beat[beat].items() if re.search(
                r"terminated|cancell?ed|superseded|closing has occurred|exercise[ds]?|상환|해지|취소|후속|정정",
                c["text"], re.I) and k not in cited]
            cited.update(followups[:4])
            review_input[beat] = dict(claims=[{"index":i, **r} for i,r in enumerate(claims,1)],
                material_source_ids=candidates, sources=[c for k,c in by_beat[beat].items() if k in cited])
    approved = {}
    exclusions = {}
    if review_input:
        task = (brief+"\n네 취재 결과의 한국어 문장과 숫자를 각각 첨부된 원문에서 독립적으로 다시 대조한다. "
                "주체·시제·단위·분모·공개일·원문 인용을 점검한다. 원문에 직접 근거 있는 정보로 오류를 고치고, "
                "실명별 거래와 점유율의 조사연도, 준공 전후 능력, 주관사/고객과 자회사/모회사 구분을 유지한다. "
                "각 분야 220~350자 내외, 1개 리드와 표의 비교행 1~4개. 표에 새로운 정보만 넣고 문어체로 쓴다. "
                "원자료 전사 카드에서는 original_quote 및 original_context로 보완 확인하며 기사 안에서 한국어 전사를 원어의 직접 인용으로 쓰지 않는다. "
                "확인할 수 없는 계약조건이나 시장분모는 구체적으로 명시한다. 감사에 통과한 내용만 아래 형식으로 반환. "
                'JSON 최상위 키는 sections이며, sections는 분야 키(competition,dilution,expansion,customers)를 가지는 객체다. '
                "각 값은 "+REVIEW_FORMAT+". 기존 취재 문장이 정확하면 approved_indices에 명시된 1부터 시작하는 index를 넣어 "
                "통과한 문장과 인용을 그대로 보존한다. 고친 문장만 claims에 "+SCHEMA+"의 행 형식으로 돌려준다. "
                "material_source_ids의 각각을 문장 proof에 직접 연결하거나 excluded_sources에 개별 사유를 쓴다. "
                "계약은 고객 실명(한국어로 옮기면 원어 이름 병기), 날짜, 계약조건을 담은 기사나 행이 있어야 반영한 것으로 본다. 집중도·총 선급금만으로 "
                "실명 계약이 설명되지는 않는다. 중복 제외는 같은 고객·계약을 설명하는 채택 행이나 출처를 지목한다. "
                "한 계약의 여러 자료는 같은 행에 근거를 함께 붙인다. 같은 건을 승인 인덱스와 교정 원고에 중복하지 않는다. "
                "일부 조건만 비공개여도 확인된 당사자·금액·계약만 먼저 게재한다. 일부 조건이 미확인이라는 이유로 확인된 계약을 통째로 제외하지 않는다.\n"
                +json.dumps(review_input, ensure_ascii=False))
        answer = run_agent(ROLES["A22"]["name"]+" · "+ROLES["A25"]["name"], task, live=False)
        sections = answer.get("sections")
        if not isinstance(sections, dict) or not set(sections).intersection(review_input):
            raise RuntimeError("심층면 원문 감사 응답에서 분야별 판정을 읽을 수 없습니다.")
        for beat in review_input:
            section = sections.get(beat)
            if not isinstance(section, dict) or not any(isinstance(section.get(k), list)
                    for k in ("claims", "approved_indices", "excluded_sources")):
                raise RuntimeError(f"{BEATS[beat][0]}의 독립 감사 판정이 누락됐습니다.")
            candidates = review_input[beat]["material_source_ids"]
            kept = _approved_indices(section.get("approved_indices"), drafts[beat])
            new, bad = _checked_rows(section.get("claims") or [], by_beat[beat])
            approved[beat] = _merge_claims(kept, new)
            rejected = _rejects(section.get("excluded_sources"), candidates, by_beat[beat], kept)
            covered = _covered(beat, kept, by_beat[beat], candidates)
            missing = [k for k in candidates if k not in covered and k not in rejected]
            if bad or missing or (drafts[beat] and not kept and not rejected):
                repair = ("독립 감사에서 이미 통과한 문장은 유지한다. 탈락한 행은 원문을 대조해 각각 복구한다. "
                          "미반영 후보의 실명·금액·기간을 기사에 추가하거나 각 카드에 구체적인 제외 사유를 적는다. "
                          "이미 근거가 검증된 취재 문장을 채택하려면 approved_indices에 원래 index를 반환한다. "
                          "형식 "+REVIEW_FORMAT+"이고 새 claims 행은 "+SCHEMA+"의 행과 같다.\n"
                          +json.dumps({**review_input[beat], "failed_rows":bad, "uncovered_source_ids":missing,
                                       "kept_text":[r["text"] for r in kept]}, ensure_ascii=False))
                checked = run_agent(ROLES["A22"]["name"]+" 심층면 인용 교정", brief+"\n"+repair, live=False)
                _merge_claims(kept, _approved_indices(checked.get("approved_indices"), drafts[beat]))
                corrected, still_bad = _checked_rows(checked.get("claims") or [], by_beat[beat])
                _merge_claims(kept, corrected)
                rejected.update(_rejects(checked.get("excluded_sources"), candidates, by_beat[beat], kept))
                if still_bad and not kept:
                    raise RuntimeError(f"{BEATS[beat][0]}에서 인용과 실제 원문이 일치하지 않습니다.")
            covered = _covered(beat, kept, by_beat[beat], candidates)
            exclusions[beat] = {k:v for k,v in rejected.items() if k not in covered}
            uncovered = set(candidates) - covered - set(exclusions[beat])
            if uncovered or (drafts[beat] and not kept and not exclusions[beat]):
                raise RuntimeError(f"{BEATS[beat][0]}의 주요 공시가 기사와 제외 사유에서 모두 누락됐습니다. "
                                   +", ".join(sorted(uncovered)))

    result = []
    audit = {"filings": examined, "beats": {}}
    for beat, cards in by_beat.items():
        claims = approved.get(beat, [])
        used = dict.fromkeys(p["id"] for row in claims for p in row["proof"])
        grouped = {}
        for key in used:
            source = cards[key]
            grouped.setdefault(source["url"], []).append(source)
        references = []
        for url, sources in grouped.items():
            first = sources[0]
            locations = list(dict.fromkeys(s["locator"] for s in sources if s["locator"]))
            locator = locations[0][:44] if locations else ""
            if len(locations) > 1:
                locator += f" 외 {len(locations)-1}곳"
            references.append(dict(title=first["title"][:56], url=url, published=first["published"], locator=locator))
        body = GAPS[beat]
        if claims:
            first = claims[0]
            body = (first["label"]+" · " if first["label"] and first["label"] not in first["text"] else "")+first["text"]
        section = dict(title=BEATS[beat][0], body=body, sources=references)
        if len(claims) > 1:
            section.update(columns=["항목", "공시에서 읽은 내용"],
                           rows=[[r["label"] or "공시 내용", r["text"]] for r in claims[1:]])
        result.append(section)
        candidates = review_input.get(beat, {}).get("material_source_ids", [])
        rejected = exclusions.get(beat, {})
        receipts = [p["id"] for r in rejected.values() for p in r.get("proof", [])]
        included = {k:[i for i,r in enumerate(claims,1) if k in _covered(beat,[r],cards,[k])]
                    for k in candidates if k not in rejected}
        audit["beats"][beat] = dict(role=BEATS[beat][1], reviewed_by=["A22", "A25"] if beat in review_input else [],
                                    status="verified" if claims else "evidence_gap", examined=len(cards),
                                    approved=claims, material_source_ids=candidates, included_rows=included, exclusions=rejected,
                                    sources={k:cards[k] for k in dict.fromkeys([*used, *candidates, *receipts])})
    return dict(sections=result, audit=audit)


def compact_coverage(coverage, overflow):
    """Copy-edit already audited claims for print without reopening the research lanes."""
    sections = coverage["sections"]
    previous = coverage["audit"].get("print_edit", {})
    original = previous.get("original_sections", sections)

    def text_rows(section):
        return [["", section["body"]], *section.get("rows", [])]

    current_length = sum(len(label) + len(body) for section in sections for label, body in text_rows(section))
    lines = re.search(r"약\s*(\d+)줄",str(overflow))
    cut = max(current_length // 7, int(lines[1]) * 48) if lines else current_length // 4
    budget = max(1,current_length-cut)
    packet = [{"title":s["title"], "entries":[dict(id=i, label=label, text=body)
               for i,(label,body) in enumerate(text_rows(s),1)]} for s in original]
    draft = run_agent("A25 공시 심층면 지면 교정",
        f"요청: {overflow}. 원문 검증이 끝난 네 분야를 순서대로 합계 {budget}자 이내로 줄인다. "
        "각 분야는 리드 1개와 꼭 필요한 행만. 같은 사실이나 조건은 합치고 정보 없는 반복 표현을 뺀다. "
        "기간·금액·단위·시장 분모·상대방·확정/계획·예외와 미확인 조건을 지킨다. 해당하는 원래 id를 묶고 모든 id를 정확히 한 번씩 쓴다. "
        '각 분야의 첫 항목에는 원래 리드(id 1)를 포함하고 label을 비운다. 나머지는 짧은 행 이름을 쓴다. JSON {"sections":[{"items":[{"ids":[1,2],"label":"","text":"..."}]}]}\n'
        + json.dumps(packet,ensure_ascii=False),live=False)
    proposed = draft.get("sections")
    if not isinstance(proposed,list) or len(proposed)!=len(original):
        raise ValueError("인쇄 교정 중 심층면 분야가 누락됐습니다.")
    for source, result in zip(original,proposed):
        items = result.get("items") if isinstance(result,dict) else None
        if not isinstance(items,list) or not items:
            raise ValueError("심층면 인쇄 교정에 빈 분야가 있습니다.")
        ids = []
        for item in items:
            refs = item.get("ids") if isinstance(item,dict) else None
            if not isinstance(refs,list) or not refs or any(type(i) is not int for i in refs) or not _clean(item.get("text")):
                raise ValueError("인쇄 교정 근거 행이 없습니다.")
            ids.extend(refs)
        if 1 not in items[0]["ids"] or sorted(ids)!=list(range(1,len(text_rows(source))+1)):
            raise ValueError("인쇄 교정 중 원래 근거 행이 누락되거나 중복됐습니다.")
    verdict = run_agent("A22 인쇄 교정 독립 대조",
        "각 분야의 교정본 items를 ids가 가리키는 승인 원문 행과 대조한다. 핵심 수치와 그 기간·주체·계약 조건·"
        "불확실성, 분모, 주식과 옵션의 구분이 살아 있어야 한다. 의미가 같은 중복 표현 제거와 표 병합은 허용한다. "
        '각 분야 순서대로 각 item에 정확히 하나씩 true(승인) 또는 false(새 사실·의미 변경·중요 사실 누락)를 준다. '
        '반려한 항목은 프로그램이 승인 원문 행을 복원한다. JSON {"accepted":[[true,false],[true]],"problems":["..."]}\n'
        + json.dumps(dict(approved=packet,edited=proposed),ensure_ascii=False),live=False)
    decisions = verdict.get("accepted")
    if not isinstance(decisions,list) or len(decisions)!=len(original):
        raise ValueError("심층면 인쇄 교정 대조 결과가 누락됐습니다.")
    edited, receipts = [], []
    for source, result, decisions_for_section in zip(original,proposed,decisions):
        items = result["items"]
        if (not isinstance(decisions_for_section,list) or len(decisions_for_section)!=len(items)
                or any(type(flag) is not bool for flag in decisions_for_section)):
            raise ValueError("심층면 인쇄 교정 행별 대조 결과가 누락됐습니다.")
        original_rows = text_rows(source)
        rows, indices = [], []
        for item, accepted in zip(items,decisions_for_section):
            if accepted:
                rows.append([_clean(item.get("label")),_clean(item["text"])])
                indices.append(item["ids"])
            else:
                for index in sorted(item["ids"]):
                    rows.append(original_rows[index-1])
                    indices.append([index])
        first_label, first_text = rows[0]
        section = dict(source, body=(first_label+" · " if first_label else "")+first_text)
        if len(rows)>1:
            section.update(columns=source.get("columns") or ["항목","공시에서 읽은 내용"],
                           rows=[[label or "공시 내용",body] for label,body in rows[1:]])
        else:
            section.pop("rows",None)
            section.pop("columns",None)
        edited.append(section)
        receipts.append(indices)
    if sum(len(a)+len(b) for s in edited for a,b in text_rows(s))>=current_length:
        raise ValueError("심층면 인쇄 교정 후 원고 분량이 줄지 않았습니다.")
    trace = dict(original_sections=original, original_rows_by_edited_row=receipts, verdict=verdict)
    return dict(coverage,sections=edited,audit=dict(coverage["audit"],print_edit=trace))
