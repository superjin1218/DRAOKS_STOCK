"""Freeze issuer evidence at an exchange close; keep every excerpt tied to its filing."""
import csv
import gzip
import hashlib
import io
import json
from collections import defaultdict
import re
import sqlite3
import time
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import market_data as market
from consensus import report_snapshot
from filing_research import ANNUAL


ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")
DOC = re.compile(r"[\w.%+-]+\.html?", re.I)
FORMS = ANNUAL | {"10-Q","40-F","6-K","8-K","S-1","S-1MEF","S-3","S-3ASR","F-1","F-3","F-3ASR",
                  "424B2","424B3","424B4","424B5","424B7","DEF 14A"}
NOTE = re.compile(r"^(?:Note\s+)?(\d{1,2})[.\s:–-]+([A-Z][\w &'(),./–-]{2,105})$")
TOPICS = {
    "사업·제품":r"we (?:are (?:a|an)|manufacture|develop|provide|operate)|our business|principal products",
    "가격·출하·수요":r"contracted backlog|aggregate transaction price|net sales per|volume of|units sold|net retention|combined ratio|interest margin|occupancy rate|net bookings",
    "현금·채권·운전자본":r"restricted cash|cash flows from operating|contract liabilit|advance payments|working capital|cash equivalents",
    "부채·약정·자본":r"maturit(?:y|ies)|conversion price|convertible|credit facilit|warrant|covenant|interest rate|borrowings",
    "주식·희석":r"diluted (?:earnings|net)|weighted.average|restricted stock units|anti.dilutive|common shares outstanding",
    "손익·회계":r"revenue recognition|deferred tax|tax credit|incentive|gross margin|impairment|capitalized",
    "사건·가이던스":r"subsequent event|financial outlook|guidance|entered into|terminated|current expects|currently expect",
}
MATCH = {k:re.compile(v,re.I) for k,v in TOPICS.items()}


def default_as_of(data_dir=None):
    from report_routes import completed_session
    return completed_session().isoformat()


def _json(path):
    if not path.is_file():
        return {}
    if path.suffix==".gz":
        with gzip.open(path,"rt",encoding="utf-8") as f:
            return json.load(f)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _rows(path):
    if path.is_file():
        with path.open(encoding="utf-8-sig",newline="") as f:
            return list(csv.DictReader(f))
    return []


def _allowed(filed, accepted, close):
    day = close.date().isoformat()
    if not isinstance(filed,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",filed) or filed > day:
        return False
    if accepted:
        try:
            stamp = datetime.fromisoformat(accepted.replace("Z","+00:00"))
            return stamp.utcoffset() is not None and stamp <= close
        except (TypeError,ValueError):
            return False
    return filed < day


def _doc_url(cik, accession, filename):
    if ACCESSION.fullmatch(accession or "") and DOC.fullmatch(filename or ""):
        return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-','')}/{filename}"
    return ""


def coverage_sources(data, cik, close):
    cik = str(cik or "").lstrip("0")
    if not cik.isdigit():
        return []
    path = Path(data)/cik/"research-supplement.json"
    entries = _json(path) if path.is_file() else []
    if not isinstance(entries,list):
        raise ValueError(f"{path.name} 자료 목록 형식 오류")
    result = {}
    for entry in entries:
        if not isinstance(entry,dict) or not entry.get("published"):
            raise ValueError(f"{path.name} 공표일 누락")
        if not _allowed(entry["published"],entry.get("accepted_at"),close):
            continue
        if (not all(isinstance(entry.get(k),str) and entry[k].strip() for k in ("id","title","text","url","locator"))
                or urlsplit(entry["url"]).scheme not in ("https","http") or not urlsplit(entry["url"]).hostname
                or not isinstance(entry.get("topics"),list) or not entry["topics"]
                or not set(entry["topics"]) <= {"competition","dilution","expansion","customers"}
                or entry["id"] in result):
            raise ValueError(f"{path.name} 근거 형식 또는 식별자 오류 · {entry.get('id')}")
        result[entry["id"]] = entry
    from filing_window import company_window
    window=company_window(data,cik,limit=32,asof=close.date())
    for r in window["evidence"]:
        topic=r["topic"]
        if topic not in {"competition","dilution","expansion","customers"} or not _allowed(r["filed"],None,close):
            continue
        key="filing-window-"+hashlib.sha256((r["source"]+topic+r["quote"]).encode()).hexdigest()[:20]
        result[key]=dict(id=key,title=r["form"],text=r["quote"],url=r["source"],published=r["filed"],
                         locator=r["locator"] or r["form"],topics=[topic])
    return list(result.values())


def _operating_sources(data,ticker,cik,close):
    """Give the editor the same dated claims as the company screen."""
    from guidance import history
    from insider_snapshot import activity
    from sector_watch import for_company
    result={}
    def add(label,day,url,quote,location,accepted=None):
        if not quote or not url or not _allowed(day,accepted,close):
            return
        key="issuer-history-"+hashlib.sha256((label+url+quote).encode()).hexdigest()[:20]
        result[key]=dict(id=key,title=label,category=label,text=quote,url=url,published=day,
                         accepted_at=accepted or "",section=label,locator=location)
    for r in history(ticker,Path(data)/cik,asof=close.date())["rows"][:24]:
        add("회사 가이던스",r["announced"],r["source"],r.get("quote"),r["period"],r.get("accepted"))
    watch=for_company(data,ticker,cik,asof=close.date())
    for r in watch["market_share_evidence"]:
        add("경쟁·시장점유율",r.get("filed"),r["source"],r["quote"],r["market"])
    for indicator in watch["sector_watch"]:
        for r in indicator.get("observations",[])[:3]:
            add("사업 운영지표",r.get("filed"),r["source"],r.get("quote"),indicator["metric"])
    for r in activity(cik,data,asof=close.date(),limit=30)["rows"]:
        if r["code"]=="P" and r["review_state"]=="확인":
            trade=" · ".join(str(x) for x in (r["date"],r["owner"],r["role"],r["security"],
                           "매수",str(r["shares"])+"주" if r["shares"] is not None else "",r["direct_indirect"]) if x)
            add("내부자 매수 공시",r["filed"],r["source"],trade,r["form"])
    return list(result.values())


def _canonical_document(url, cik, accession):
    try:
        filename = urlsplit(url or "").path.split("/")[-1]
    except ValueError:
        return ""
    expected = _doc_url(cik,accession,filename)
    return expected if expected and expected==url else ""


def _submissions(data, cik):
    return _json(_submissions_path(data,cik))


def _submissions_path(data,cik):
    return data.parent/".cache"/"filing-research"/"submissions"/f"{cik}.json.gz"


def _refresh_window(data,cik,close):
    """Recent sessions require a post-close index within the collector's 22-hour cache lifetime."""
    from report_routes import completed_session
    age=(completed_session()-close.date()).days
    if not 0<=age<=3:
        return None
    path=_submissions_path(data,cik)
    stamp=path.stat().st_mtime if path.is_file() else 0
    now=time.time()
    if stamp>=close.timestamp() and now-stamp<22*3600:
        return None
    return int(now//(22*3600))


def _refresh_submissions(data,cik):
    raw=json.loads(market._get(f"https://data.sec.gov/submissions/CIK{int(cik):010}.json"))
    if not isinstance(raw,dict) or str(raw.get("cik","")).lstrip("0")!=cik:
        raise ValueError("SEC 제출목록 발행사 불일치")
    recent=raw.get("filings",{}).get("recent",{})
    keys=("accessionNumber","filingDate","primaryDocument","form","acceptanceDateTime")
    if not all(isinstance(recent.get(k),list) for k in keys) or not recent["accessionNumber"] or len({len(recent[k]) for k in keys})!=1:
        raise ValueError("SEC 제출목록 응답 불완전")
    if not all(isinstance(a,str) and ACCESSION.fullmatch(a) for a in recent["accessionNumber"]):
        raise ValueError("SEC 공시 접수번호 형식 불일치")
    previous=_submissions(data,cik)
    previous_times=previous.get("filings",{}).get("recent",{}).get("acceptanceDateTime",[])
    if max(previous_times,default="")>max(recent["acceptanceDateTime"]):
        raise ValueError("가져온 SEC 제출목록이 저장본보다 오래됨")
    market._atomic(_submissions_path(data,cik),gzip.compress(json.dumps(raw,separators=(",",":")).encode(),compresslevel=4))
    return raw


def _local_filing_rows(data,cik):
    path=data/"filing_research.sqlite3"
    if not path.is_file():
        return [], []
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=10) as db:
        db.row_factory=sqlite3.Row
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "filings" not in tables:
            return [], []
        docs=[dict(r) for r in db.execute("SELECT accession,form,filed AS date,period AS report,url,items,description FROM filings WHERE cik=?",(cik,))]
        snippets = [dict(r) for r in db.execute("SELECT accession,category,code,label,section,quote FROM evidence WHERE cik=? ORDER BY accession,category,code,quote",(cik,))] if "evidence" in tables else []
    return docs, snippets


def _inventory(data, item, close, raw=None):
    cik = item["cik"]
    meta = _json(data/cik/"metadata.json")
    saved, snippets = _local_filing_rows(data,cik)
    collected = {}
    for record in [*meta.get("filings",[]),*saved]:
        acc=record.get("accession")
        if acc and _canonical_document(record.get("url"),cik,acc):
            collected[acc]=dict(record)
    raw = _submissions(data,cik) if raw is None else raw
    recent = raw.get("filings",{}).get("recent",{}) if str(raw.get("cik","")).lstrip("0") == cik else {}
    for index,acc in enumerate(recent.get("accessionNumber",[])):
        def value(field):
            column=recent.get(field,[])
            return column[index] if index<len(column) else ""
        url = _doc_url(cik,acc,value("primaryDocument"))
        if url:
            collected[acc]=dict(accession=acc,form=value("form"),date=value("filingDate"),
                                report=value("reportDate"),accepted_at=value("acceptanceDateTime"),url=url,
                                items=value("items"),description=value("primaryDocDescription"))
    eligible = {acc:r for acc,r in collected.items()
                if r.get("form","").removesuffix("/A") in FORMS and _allowed(r.get("date"),r.get("accepted_at"),close)}
    return eligible, snippets, meta


def _fact_rows(data,cik,docs,close):
    path=data/"financials_10y.zip"
    rows=[]
    if path.is_file():
        with zipfile.ZipFile(path) as archive:
            member=f"{cik}/facts.csv"
            if member in archive.NameToInfo:
                with archive.open(member) as f:
                    rows=list(csv.DictReader(io.TextIOWrapper(f,encoding="utf-8-sig",newline="")))
    from sec_bulk import read as bulk_facts
    rows.extend(bulk_facts(data,cik))
    # Local curated facts supersede the same source/tag row when the archive and local copy overlap.
    for name in ("facts.csv","supplemental_facts.csv","shareholder_facts.csv","shareholder_supplement.csv"):
        rows.extend(_rows(data/cik/name))
    from statement_revenue import observations as statement_sales
    rows.extend(statement_sales(data,cik))
    filtered={}
    for r in rows:
        if not r.get("source") or not r.get("end") or r["end"]>str(r.get("filed","")):
            continue
        acc = ACCESSION.search(r["source"])
        if acc:
            accession = acc.group()
        else:
            compact = re.search(r"/(\d{18})/",r["source"])
            flat = compact[1] if compact else ""
            accession = f"{flat[:10]}-{flat[10:12]}-{flat[12:]}" if flat else ""
        accepted=r.get("accepted_at") or docs.get(accession,{}).get("accepted_at")
        if _allowed(r.get("filed"),accepted,close):
            key=tuple(r.get(k,"") for k in ("metric","start","end","filed","currency","source","priority"))
            filtered[key] = {**r,"accepted_at":accepted} if accepted else r
    return list(filtered.values())


def _prices(data,ticker,close):
    folder=data/"prices"
    meta=_json(folder/f"{ticker}.json")
    day=close.date().isoformat()
    subsequent=1.0
    for split,ratio in (meta.get("splits") or {}).items():
        if split>day:
            ratio=market._num(ratio)
            if ratio is None or ratio<=0:
                return []
            subsequent*=ratio
    rows=[]
    for r in _rows(folder/f"{ticker}.csv"):
        value=market._num(r.get("close"))
        if value is not None and value>0 and r.get("date") and r["date"]<=day:
            rows.append(dict(date=r["date"],close=value*subsequent))
    return sorted(rows,key=lambda r:r["date"])


def _focus(docs):
    ordered=sorted(docs.values(),key=lambda r:(r["date"],r.get("accepted_at",""),r["accession"]),reverse=True)
    annual=next((r for r in ordered if r["form"] in ANNUAL),None)
    since=[r for r in ordered if not annual or r["date"]>=annual["date"]]
    # Keep the annual baseline, latest interim, and every intervening material filing in the inventory.
    primary=[r for r in since if r["form"].removesuffix("/A") in ANNUAL|{"10-Q"}]
    material=[r for r in since if r not in primary]
    return ordered,primary[:5]+material[:5]


def _digest_document(path):
    if not path.exists():
        return ""
    with path.open("rb") as f:
        f.seek(-8,2) # Gzip CRC and uncompressed size cover the exact cached block set.
        return f.read().hex()


def _offering_sources(data,cik,close):
    from industry_roles import by_issuer
    from classification_review import business_changes,history
    known={ (r["code"],r["source"],r["quote"]):r for r in (*history(data,cik,close.date().isoformat()),*by_issuer(data).get(cik,())) }
    changes=[r for r in business_changes(data,cik) if _allowed(r["date"],None,close)]
    retired={r["code"]:r["date"] for r in changes if r["code"]}
    sources=[dict(id="offering-"+hashlib.sha256((r["code"]+r["source"]+r["quote"]).encode()).hexdigest()[:16],
                 title=r["detail"],url=r["source"],published=r["date"],accepted_at="",section=r["stage"],
                 locator=r["code"]+" · "+r["stage"],text=r["quote"],category="사업·제품")
            for r in known.values() if _allowed(r["date"],None,close) and r["date"]>retired.get(r["code"],"")]
    for r in changes:
        sources.append(dict(id="disposal-"+hashlib.sha256((r["source"]+r["quote"]).encode()).hexdigest()[:16],
                title=r["detail"],url=r["source"],published=r["date"],accepted_at="",section=r.get("stage") or "사업 매각·종료",
                locator=r["code"] or "사업 변동",text=r["quote"],category="사업·제품"))
    return sources


def _snapshot_fingerprint(data,ticker,cik,close,docs,snippets,facts,prices,consensus,refresh_window,sample_bytes=None,supplement=None):
    h=hashlib.sha256()
    def add(value):
        h.update(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode())
    add([ticker,cik,close.isoformat()])
    add(consensus)
    add(coverage_sources(data,cik,close) if supplement is None else supplement)
    add(_offering_sources(data,cik,close))
    if not cik.isdigit():
        return h.hexdigest()
    add(_operating_sources(data,ticker,cik,close))
    from peer_valuation import value_on
    add(value_on(data,ticker,cik,close.date().isoformat()))
    if refresh_window is not None:
        add(["SEC 제출목록 갱신 대기",refresh_window])
    _, selected=_focus(docs)
    add(sorted((r["accession"],r["date"],r["url"],r.get("accepted_at")) for r in docs.values()))
    add([(r["accession"],_digest_document(data.parent/".cache"/"filing-research"/"texts"/(r["accession"]+".json.gz"))) for r in selected])
    add([r for r in snippets if r["accession"] in docs])
    add(facts)
    add(prices)
    special=data/"report_sources"/f"{ticker}_{close.date().isoformat()}.json"
    if sample_bytes is not None:
        h.update(sample_bytes)
    elif special.is_file():
        h.update(special.read_bytes())
    return h.hexdigest()


def fingerprint(item,as_of,data_dir):
    """No network access in the enqueue path."""
    from report_routes import session_close
    data=Path(data_dir)
    close=session_close(as_of)
    cik=str(item.get("cik") or "").lstrip("0")
    ticker=market._ticker(item["ticker"])
    consensus=report_snapshot(data,ticker,close)
    if not cik.isdigit():
        return _snapshot_fingerprint(data,ticker,cik,close,{},[],[],[],consensus,None)
    docs,snippets,_=_inventory(data,{"cik":cik},close)
    return _snapshot_fingerprint(data,ticker,cik,close,docs,snippets,_fact_rows(data,cik,docs,close),
                                 _prices(data,ticker,close),consensus,_refresh_window(data,cik,close))


def _load_document(record,data,runtime,fetch):
    acc=record["accession"]
    primary=data.parent/".cache"/"filing-research"/"texts"/(acc+".json.gz")
    cache=runtime/"report_sources"/(acc+".json.gz")
    links=runtime/"report_sources"/(acc+".exhibits.json")
    for path in (primary,cache):
        if path.is_file():
            return _json(path), _json(links) or []
    if not fetch:
        return [], []
    from bs4 import BeautifulSoup
    from tools.collect_research_filings import _blocks
    raw=market._get(record["url"])
    if len(raw)>24*1024*1024:
        raise ValueError("공시 원문 처리 한도 초과")
    blocks=_blocks(raw)
    if not blocks or sum(map(len,blocks))<200:
        raise ValueError("공시 원문에 읽을 수 있는 본문 부족")
    exhibits=[]
    for a in BeautifulSoup(raw,"lxml").find_all("a",href=True):
        href=a["href"].split("#")[0]
        title=" ".join(a.stripped_strings)
        if DOC.fullmatch(href) and re.search(r"ex(?:hibit)?[-_.]?\d|credit agreement|indenture|warrant",href+" "+title,re.I):
            exhibits.append(dict(title=title[:160] or href,url=record["url"].rsplit("/",1)[0]+"/"+href))
    cache.parent.mkdir(parents=True,exist_ok=True)
    market._atomic(cache,gzip.compress(json.dumps(blocks,ensure_ascii=False).encode()))
    market._atomic(links,json.dumps(exhibits,ensure_ascii=False).encode())
    return blocks, exhibits


def _contract_exhibits(record,runtime):
    """Follow the SEC exhibit-table type and title, always within the same accession directory."""
    from bs4 import BeautifulSoup
    from tools.collect_research_filings import _blocks
    folder=runtime/"report_sources"
    acc=record["accession"]
    cache=folder/f"{acc}.contracts.json"
    if cache.is_file():
        return _json(cache)
    directory=record["url"].rsplit("/",1)[0]+"/"
    page=market._get(directory+acc+"-index.htm")
    index=BeautifulSoup(page,"lxml")
    result=[]
    for tr in index.select("table.tableFile tr"):
        cells=tr.find_all("td")
        if len(cells)<4:
            continue
        ex_type=cells[3].get_text(" ",strip=True).upper()
        anchor=cells[2].find("a",href=True)
        label=cells[1].get_text(" ",strip=True)
        if not re.match(r"^EX-(?:4|10)(?:\.|$)",ex_type) or not anchor:
            continue
        target=urljoin(directory,anchor["href"])
        if target.rsplit("/",1)[0]+"/"!=directory or not DOC.fullmatch(target.rsplit("/",1)[-1]):
            continue
        result.append(dict(title=label or ex_type,url=target,form=ex_type,accession=acc))
    result.sort(key=lambda r:0 if re.search(r"credit|loan|warrant|indenture|convert|supply agreement",r["title"],re.I) else 1)
    temporary_failure=False
    for contract in result[:1]:
        try:
            doc=market._get(contract["url"])
            blocks=_blocks(doc) if len(doc)<=12*1024*1024 else []
            if blocks:
                passages,_=_extract({**record,**contract},blocks)
                for i,s in enumerate(passages):
                    s["id"]=f"{acc}-contract-{i+1}"
                contract["sources"]=passages
        except (OSError,RuntimeError,ValueError):
            temporary_failure=True
    if not temporary_failure:
        market._atomic(cache,json.dumps(result,ensure_ascii=False).encode())
    return result


def _extract(record,blocks):
    """Keep verbatim paragraphs and numbered-note inventory with original block locations."""
    headings=[]
    selected={topic:[] for topic in MATCH}
    section=record["form"]
    for number,text in enumerate(blocks,1):
        if not isinstance(text,str):
            continue
        heading=NOTE.fullmatch(text)
        if heading and (" " in heading[2] or 2<len(heading[2])<35) and not re.search(r"\d{4}",heading[2]):
            section=text
            if text not in headings:
                headings.append(text)
        if not 45<=len(text)<=16000:
            continue
        for topic,pattern in MATCH.items():
            match=pattern.search(text)
            if not match:
                continue
            score=min(5,len(pattern.findall(text))) + (3 if re.search(r"[\d,]+(?:\.\d+)?\s*(?:%|GW|billion|million)",text,re.I) else 0)
            if topic=="사업·제품" and re.search(r"we (?:are|manufacture|produce|design|provide)",text,re.I):
                score+=3
            start=max(0,match.start()-220)
            snippet=text[start:start+1400]
            selected[topic].append((score,number,section,snippet))
    sources=[]
    for topic,options in selected.items():
        if not options:
            continue
        chosen=sorted(options,key=lambda x:(-x[0],x[1]))[:2]
        content="\n".join(x[3] for x in chosen)
        label=" · ".join(dict.fromkeys(x[2] for x in chosen))
        location=", ".join(str(x[1]) for x in chosen)
        sources.append(dict(id=f"{record['accession']}-{list(MATCH).index(topic)+1}",title=record["form"]+" · "+topic,
            url=record["url"],published=record["date"],accepted_at=record.get("accepted_at",""),section=label,
            locator=f"{label} · 원문 단락 {location}",text=content,category=topic))
    return sources,headings


def _financial_sources(rows):
    # The stored XBRL columns are normalized observations, not a verbatim passage from the filing.
    groups=defaultdict(list)
    fields={"revenue","operating_income","income","tax","pretax","cash","equity","total_equity",
            "shares","liabilities","gross_debt","debt_current","debt_noncurrent"}
    for r in rows:
        if r["metric"] in fields and r["source"].startswith("https://www.sec.gov/Archives/"):
            groups[r["source"]].append(r)
    result=[]
    ordered=sorted(groups.items(),key=lambda pair:max(r["filed"] for r in pair[1]),reverse=True)
    for url,group in ordered[:8]:
        end=max(r["end"] for r in group)
        recent=sorted((r for r in group if r["end"]==end),key=lambda r:(r["metric"],r.get("start",""),str(r.get("priority",""))))
        if not recent:
            continue
        lines=[]
        income_tags=market.TAGS["income"].split()
        for r in recent[:36]:
            metric=r["metric"]
            if metric=="income" and str(r.get("priority","")).isdigit():
                priority=int(r["priority"])
                if priority < len(income_tags):
                    metric += " ("+income_tags[priority]+")"
            lines.append(f"{metric} | {r.get('start','') or 'instant'} – {r['end']} | {r['value']} {r['currency']}")
        text="\n".join(lines)
        result.append(dict(id="xbrl-"+hashlib.sha256(url.encode()).hexdigest()[:16],
                           title="SEC XBRL 재무 관측값 "+end,url=url,published=max(r["filed"] for r in recent),
                           section="연결 재무제표 · 추출 행",locator=f"최근 결산일 {end} · 행별 통화와 기간",
                           text=text,category="XBRL",source_type="normalized_xbrl"))
    return result


def collect_evidence(item,as_of,data_dir,runtime_dir):
    from report_routes import session_close
    close=session_close(as_of)
    day=close.date().isoformat()
    data,runtime=Path(data_dir),Path(runtime_dir)
    ticker=market._ticker(item["ticker"])
    cik=str(item.get("cik") or "").lstrip("0")
    company=dict(ticker=ticker,cik=cik,name=item.get("name",ticker),kind=item.get("kind",""))
    evidence=dict(as_of=day,cutoff=close.isoformat(),company=company,facts=[],filings=[],sources=[],
                  business="",observations={},prices=_prices(data,ticker,close),gaps=[],note_inventory=[],
                  exhibits=[],segments=[],consensus=report_snapshot(data,ticker,close),
                  coverage_sources=coverage_sources(data,cik,close))
    if not cik.isdigit():
        evidence["gaps"].append("CIK가 확인되지 않아 발행사 공시를 연결할 수 없음")
        evidence["input_fingerprint"]=_snapshot_fingerprint(data,ticker,cik,close,{},[],[],[],evidence["consensus"],None)
        return evidence
    refresh_window=_refresh_window(data,cik,close)
    refreshed=None
    if refresh_window is not None:
        try:
            refreshed=_refresh_submissions(data,cik)
            refresh_window=None
        except (ValueError,OSError,RuntimeError,TypeError,AttributeError):
            evidence["gaps"].append("SEC 최신 제출목록 조회 실패 · 저장본 이후 발생한 신규 공시의 누락 여부 미확인")
    docs,snippets,meta=_inventory(data,company,close,refreshed)
    ordered,selected=_focus(docs)
    evidence["filings"]=ordered
    evidence["facts"]=_fact_rows(data,cik,docs,close)
    from peer_valuation import value_on
    evidence["valuation_as_of"]=value_on(data,ticker,cik,day)
    sample=data/"report_sources"/f"{ticker}_{day}.json"
    sample_bytes=sample.read_bytes() if sample.is_file() else b""
    evidence["input_fingerprint"]=_snapshot_fingerprint(data,ticker,cik,close,docs,snippets,evidence["facts"],
                                                        evidence["prices"],evidence["consensus"],refresh_window,sample_bytes,
                                                        evidence["coverage_sources"])
    evidence["sources"].extend(_financial_sources(evidence["facts"]))
    evidence["sources"].extend(_offering_sources(data,cik,close))
    evidence["sources"].extend(_operating_sources(data,ticker,cik,close))
    attempts=0
    contract_budget=1
    filing_texts=defaultdict(list)
    for record in selected:
        acc=record["accession"]
        cached=any(p.is_file() for p in (data.parent/".cache"/"filing-research"/"texts"/(acc+".json.gz"),
                                          runtime/"report_sources"/(acc+".json.gz")))
        allow_fetch=not cached and attempts<2
        attempts+=int(allow_fetch)
        try:
            blocks,exhibits=_load_document(record,data,runtime,allow_fetch)
        except (OSError,RuntimeError,ValueError):
            blocks,exhibits=[],[]
        if not blocks:
            evidence["gaps"].append(f"{record['form']} {record['date']} 원문 전체 미확보")
            continue
        passages,notes=_extract(record,blocks)
        evidence["sources"].extend(passages)
        filing_texts[record["url"]].extend(passages)
        evidence["note_inventory"].append(dict(accession=acc,url=record["url"],form=record["form"],
                notes=notes,state="주석 표제 추출" if notes else "번호가 있는 주석 표제 미확인"))
        evidence["exhibits"].extend({**r,"accession":acc,"status":"첨부목록 확인 · 계약 본문 미검토"} for r in exhibits)
        if contract_budget and (record["form"] in ANNUAL or re.search(r"1\.01|2\.03",record.get("items",""))):
            contract_budget-=1
            try:
                contracts=_contract_exhibits(record,runtime)
                for contract in contracts:
                    retrieved=contract.get("sources",[])
                    evidence["sources"].extend(retrieved)
                    evidence["exhibits"].append(dict(accession=acc,title=contract["title"],url=contract["url"],
                        status="계약 원문 발췌" if retrieved else "첨부목록 확인 · 계약 본문 미검토"))
            except (OSError,RuntimeError,ValueError):
                evidence["gaps"].append(f"{record['date']} 계약 첨부 목록 조회 실패")
    selected_ids={r["accession"] for r in selected}
    seen_text=set()
    descriptions=[]
    for i,r in enumerate(snippets):
        if r["accession"] not in selected_ids or not r.get("quote") or r["quote"] in seen_text:
            continue
        seen_text.add(r["quote"])
        rec=docs[r["accession"]]
        if r["category"]=="business_description":
            descriptions.append((rec["date"],r["quote"]))
        snippet_id=hashlib.sha256((r["category"]+"|"+r["quote"]).encode()).hexdigest()[:12]
        evidence["sources"].append(dict(id=f"filing-{r['accession']}-{snippet_id}",title=rec["form"]+" · "+r["label"],
                url=rec["url"],published=rec["date"],accepted_at=rec.get("accepted_at",""),section=r["section"],
                locator=r["section"],text=r["quote"],category=r["category"]))
    if descriptions:
        latest=max(d for d,_ in descriptions)
        evidence["business"]=" ".join(t for d,t in descriptions if d==latest)[:3000]
    elif any(r["category"]=="사업·제품" for r in evidence["sources"]):
        evidence["business"]=next(r["text"] for r in evidence["sources"] if r["category"]=="사업·제품")
    evidence["industry"]=meta.get("industry","")
    if not any(r["category"]!="XBRL" for r in evidence["sources"]):
        evidence["gaps"].append("연결된 공시 본문 미확보 · 사업 및 주석 조사 제한")
    if not evidence["exhibits"]:
        evidence["gaps"].append("계약 첨부 원문 검토 범위 미확인")
    for seg in _rows(data/cik/"segments.csv"):
        source=seg.get("source")
        eligible=next((r for r in ordered if source==r["url"]),None)
        if eligible:
            evidence["segments"].append({**seg,"published":eligible["date"]})
    # The sample is a frozen publication-time collection and is never applied to another cutoff.
    if ticker=="FSLR" and sample_bytes:
        import fslr_case
        fixture=fslr_case.case_evidence(day,fixture=json.loads(sample_bytes))
        if fixture:
            evidence["case_fixture"]=fixture
            specialized=fslr_case.case_model(day,fixture=fixture)
            evidence["case_model"]=specialized
            evidence["observations"]=fixture["facts"]
            core=next((r for r in evidence["sources"] if r["category"]=="가격·출하·수요" and r["title"].startswith("10-Q")),None)
            for s in fixture["sources"]:
                original=[s.get("text") or s.get("quote","")]
                original.extend(x["text"] for x in filing_texts.get(s["url"],[]))
                evidence["sources"].append({**s,"text":"\n".join(filter(None,original)),
                                            "locator":s.get("section",""),"category":"샘플 검증 원문"})
            if core and not evidence["business"]:
                evidence["business"]=core["text"]
            price=fixture["facts"].get("close")
            if price and price["period"]==day:
                evidence["prices"]=[r for r in evidence["prices"] if r["date"]!=day]+[
                    dict(date=day,close=price["value"],source=price["source"])]
    if not evidence["prices"] or evidence["prices"][-1]["date"]!=day:
        evidence["gaps"].append("기준 거래일 종가 미확인")
    return evidence
