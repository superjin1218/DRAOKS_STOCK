"""Write one Korean newspaper article from the audited, date-frozen research record."""
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from codex_bridge import run_agent
from report_methods import publication_history
from report_editor import METRICS, _catalog, _consensus_revenue_comparison, _reviewed, build_spec


SKILL_FILE = Path(__file__).parent / "skills" / "equity-newspaper-brief" / "SKILL.md"
NUMBER = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*(?:조|억|백만|십만|천만|만|천)?")
SCALE = {"조":10**12, "억":10**8, "천만":10**7, "백만":10**6, "십만":10**5, "만":10**4, "천":10**3}
MILLIONS = re.compile(r"([−-]?[\d,]+(?:\.\d+)?)\s*백만\s*(달러|USD|원)")
HEADLINE_FIGURE = re.compile(r"([\d,]+(?:\.\d+)?)\s*(기가와트시|기가와트|메가와트시|메가와트|GWh|MWh|GW|MW|%|센트|달러|억\s*달러|만\s*달러)",re.I)
PER_UNIT = re.compile(r"(?<![\d.,])1\s*(와트|[wW]|주)(?:\s*당|\s*기준|\s*에)")
YEAR_AGO = re.compile(r"(?<![\d.,])1\s*년\s*전")
CURRENT_PER = re.compile(r"(?:현재(?:의)?|보고서\s*기준일(?:의)?)\s*(?:후행\s*)?(?:PER|주가수익비율)\s*(?:은|는|이|가)?\s*(?:약\s*)?([\d,]+(?:\.\d+)?)\s*배",re.I)


class InsufficientEvidence(ValueError):
    """The frozen job has no publishable factual company evidence."""


class _DraftIssue(ValueError):
    def __init__(self, index, message):
        super().__init__(message)
        self.index = index


def _money_words(match):
    raw, currency = match.groups()
    amount = Decimal(raw.replace("−","-").replace(",","")) * 10**6
    remaining, parts = abs(amount), []
    for divisor,label in ((10**12,"조"),(10**8,"억"),(10**4,"만")):
        whole = int(remaining // divisor)
        if whole:
            parts.append(f"{whole:,}{label}")
        remaining %= divisor
    if remaining or not parts:
        parts.append(format(remaining, ",f").rstrip("0").rstrip(".") if remaining % 1 else f"{int(remaining):,}")
    return ("−" if amount<0 else "") + " ".join(parts) + " " + ("달러" if currency=="USD" else currency)


def _numbers(text):
    amounts, total, last_scale, last_end = set(), None, 0, 0
    for match in NUMBER.finditer(text):
        digits, scale = re.fullmatch(r"([\d,.]+)\s*(.*)", match.group().strip()).groups()
        multiplier = SCALE.get(scale, 1)
        value = Decimal(digits.replace(",", "")) * multiplier
        if total is not None and scale and last_scale > multiplier and not text[last_end:match.start()].strip():
            total += value       # 13억 4,030만 달러 = 1,340.3백만 달러
        else:
            if total is not None:
                amounts.add(total)
            total = value
        last_scale, last_end = multiplier, match.end()
    if total is not None:
        amounts.add(total)
    return amounts


def _support_numbers(card):
    text = card["text"]
    numbers = _numbers(text)
    # Only monetary cells inherit a unit, which can be introduced in the preceding prose.
    money_unit = r"백만\s*(?:달러|USD|원|KRW|EUR|유로)|USD millions"
    stated_scale = re.search(r"(?:금액은|단위는?)\s*(?:"+money_unit+r")",text,re.I)
    indices = []
    for line in text.splitlines():
        parts = [v.strip() for v in line.split(" / ")]
        if len(parts)<2:
            indices = []
            continue
        if not any(re.fullmatch(r"[-−+]?\d[\d,.]*",v) for v in parts[1:]):
            # A monetary unit in the first column applies to all period columns.
            first_unit = bool(re.fullmatch(money_unit,parts[0],re.I))
            indices = [i for i,col in enumerate(parts) if i>0 and (
                (first_unit and re.search(r"년|분기|기간|FY",col)) or re.search(money_unit,col,re.I) or
                (stated_scale and re.fullmatch(r"(?:연간 )?매출(?:액)?|영업(?:이익|손익)|(?:보통주 귀속 |지배기업 귀속 )?순(?:이익|손익)|설비투자|기말현금|CFO",col)))]
            continue
        for i in indices:
            if i<len(parts) and re.fullmatch(r"[-−+]?\d[\d,.]*",parts[i]):
                numbers |= {v*10**6 for v in _numbers(parts[i])}
    return numbers


def _unit_one(match, support):
    unit = match[1]
    equivalent = r"와트당|W당|/W|per watt" if unit.lower() in {"와트","w"} else r"주당|/주|/share|per share"
    return match.group()[1:] if re.search(equivalent,support,re.I) else match.group()


def _headline_figures(text):
    units = {"기가와트":"gw","기가와트시":"gwh","메가와트":"mw","메가와트시":"mwh"}
    return {(Decimal(value.replace(",","")),units.get(unit,unit.casefold().replace(" ","")))
            for value,unit in HEADLINE_FIGURE.findall(text)}


def _citation(source):
    return {k:source[k] for k in ("title","url","published","locator") if source.get(k)}


def _numbers_table(page, index, currency):
    rows, cols = page.get("rows", []), page.get("columns", [])
    if len(rows) < 2 or not 2 <= len(cols) <= 4:
        return None
    # Keep comparable observations. Narrative, risk, process and checklist rows
    # belong in the private dossier even if a legal section number appears in them.
    numeric = lambda r: any(re.fullmatch(r"[+−-]?[\d,.]+(?:%|배|달러)?",str(v).strip()) for v in r[1:])
    if not all(numeric(r) for r in rows):
        return None
    title = page["title"]
    header = " ".join(cols)
    first_column = " ".join(str(r[0]) for r in rows)
    if not re.search(r"(?:20\d\d|[12]\dQ[1-4]|분기|개월|분기말|결산일|연간|회계연도)",header+" "+first_column):
        return None
    if not re.search(r"백만|달러|원\)|센트|GW|%|비율|배\)|주당",header):
        if index in (6,7,11) and "매출" in header:
            title += f" (백만 {currency})"
        else:
            return None
    return dict(title=title,columns=cols,rows=rows[-3:] if index==6 else rows[:3])


def _footnotes(used, cards, sources, text):
    urls = list(dict.fromkeys(u for k in used for u in cards[k]["sources"]))
    if len(urls) <= 4:
        return [sources[u] for u in urls]
    chosen = []
    if re.search(r"종가|기준일 주가",text):
        price_url = next((u for u in urls if re.search(r"종가|시세|historical prices",sources[u]["title"],re.I)),None)
        if price_url:
            chosen.append(price_url)
    uncovered = [k for k in used if cards[k]["sources"] and not set(chosen).intersection(cards[k]["sources"])]
    while len(chosen)<4 and len(chosen)<len(urls):
        other = (u for u in urls if u not in chosen)
        score = lambda u:(sum(u in cards[k]["sources"] for k in uncovered),
                          sum(u in cards[k]["sources"] for k in used))
        best = max(other,key=score)
        chosen.append(best)
        uncovered = [k for k in uncovered if best not in cards[k]["sources"]]
    return [sources[u] for u in chosen]


SECTOR_ROWS = {
    "banks": {
        "nim":("순이자마진","%",False),
        "avg_earning_assets":("평균 이자수익자산","money",False),
        "tbv_per_common_share":("보통주 1주당 유형장부가치","per_share",True)},
    "saas": {
        "ending_arr":("기말 연환산 반복매출","money",True),
        "new_arr":("분기 신규 연환산 반복매출","money",False)},
}


def _observation_period(period, end, instant):
    dates = re.findall(r"\d{4}-\d{2}-\d{2}",str(period))
    if len(dates)==1:
        return dates[0]+" 기말" if instant and dates[0]==end else None
    if len(dates)==2 and not instant and dates[-1]==end:
        try:
            duration = (date.fromisoformat(dates[-1])-date.fromisoformat(dates[0])).days
        except ValueError:
            return None
        if 75<=duration<=102:
            return " ~ ".join(dates)
    return None


def _sector_observations(profile, currency, end, investigations, catalog, add_source):
    defs = SECTOR_ROWS.get(profile,{})
    grouped = {}
    unit = currency.casefold()
    for result in (investigations or {}).values():
        for r in result.get("observations",[]):
            metric = r.get("metric")
            if metric not in defs or r.get("verified") is not True or str(r.get("scope","")).lower()!="company":
                continue
            source = catalog.get(r.get("source_id"))
            quote = " ".join(str(r.get("quote") or "").split())
            if not source or len(quote)<10 or quote not in " ".join(str(source.get("text") or source.get("quote") or "").split()):
                continue
            label, kind, instant = defs[metric]
            period = _observation_period(r.get("period",""),end,instant)
            value = r.get("value")
            if not period or type(value) not in (float,int) or not Decimal(str(value)).is_finite():
                continue
            value = Decimal(str(value))
            forms={format(value,"f"),format(value,",f")}
            if value==value.to_integral_value():
                forms.update({str(int(value)),f"{int(value):,}"})
            # SEC's flattened HTML may join adjacent cells, e.g. 255,274|3,410.
            # Accept a comma-grouped next cell only after a comma-grouped amount.
            direct = any(re.search(r"(?<![\d,.])"+re.escape(form)+r"(?!\d|\.\d)",quote) for form in forms)
            joined = any("," in form and re.search(r"(?<![\d,.])"+re.escape(form)+r"(?=\d{1,3},\d{3})",quote) for form in forms)
            if not direct and not joined:
                continue
            recorded_unit = str(r.get("unit","")).casefold().strip()
            if kind=="%" and recorded_unit=="%":
                shown, normalized = f"{value:,f}%", value
            elif kind=="per_share" and recorded_unit==unit+"/share":
                shown, normalized = f"{value:,f} {currency}/주",value
            elif kind=="money" and recorded_unit in {unit,unit+" m",unit+" million",unit+" millions"}:
                normalized = value / 10**6 if recorded_unit==unit else value
                shown = f"{normalized:,f} 백만 {currency}"
            else:
                continue
            # Preserve the full original observation and quote, not just the formatted number.
            key=(metric,period)
            matches=grouped.setdefault(key,{})
            entry=matches.setdefault(normalized,dict(row=[label,period,shown],receipts=[]))
            receipt={k:r[k] for k in ("source_id","quote","value","unit","period","scope","metric")}
            if receipt not in entry["receipts"]:
                entry["receipts"].append(receipt)
    entries=[]
    for metric in defs:
        matches=[values for (m,_),values in grouped.items() if m==metric]
        if len(matches)==1 and len(matches[0])==1:
            entries.append(next(iter(matches[0].values())))
    if not entries:
        return None,None
    receipts=[r for entry in entries for r in entry["receipts"]]
    rows=[entry["row"] for entry in entries]
    urls=list(dict.fromkeys(add_source(catalog[r["source_id"]]) for r in receipts))
    title="은행 영업·자본 지표" if profile=="banks" else "구독 매출 지표"
    table=dict(title=title,columns=["항목","기준 기간","값(단위)"],rows=rows)
    card=dict(text=title+"\n"+"\n".join(" / ".join(row) for row in rows),sources=urls,receipts=receipts)
    return card,table


def _bank_income(history, evidence, catalog, currency, add_source):
    if history.get("income_label")!="보통주 귀속 순이익":
        return None,None
    facts = [f for f in evidence.get("facts",[]) if f.get("metric")=="income" and str(f.get("priority"))=="0"
             and f.get("currency")==currency and f.get("source") in catalog]
    rows, receipts = [], []
    for q in history.get("quarters",[])[-4:]:
        amount = q.get("income")
        if type(amount) not in (int,float):
            continue
        matches = [f for f in facts if f.get("end")==q.get("date")
                   and _observation_period(str(f.get("start"))+"/"+str(f.get("end")),q["date"],False)
                   and str(f["source"]) in q.get("sources",[]) and Decimal(str(f["value"]))==Decimal(str(amount))]
        if matches:
            f=matches[-1]
            rows.append([q["date"],f"{Decimal(str(amount))/10**6:,.1f}"])
            receipts.append({k:f.get(k) for k in ("metric","priority","value","currency","start","end","source","filed")})
    if not rows:
        return None,None
    title="분기별 보통주 귀속 순이익"
    columns=["분기말",f"보통주 귀속 순이익(백만 {currency})"]
    table=dict(title=title,columns=columns,rows=rows)
    urls=list(dict.fromkeys(add_source(catalog[r["source"]]) for r in receipts))
    card=dict(text=title+"\n"+" / ".join(columns)+"\n"+"\n".join(" / ".join(row) for row in rows),
              sources=urls,receipts=receipts)
    return card,table


def _packet(item, evidence, investigations, model, checks, role_log):
    historical = publication_history(evidence,model.get("history",{}),model.get("profile"))
    model = {**model,"history":historical}
    dossier = build_spec(item, evidence, investigations, model, checks, role_log)
    catalog = _catalog(evidence)
    cards, tables = {}, {}
    sources = {}
    income_label = historical.get("income_label")
    profile = model.get("profile")
    quarter_dates = {}
    for fact in evidence.get("facts",[]):
        start, end = fact.get("start") or "", fact.get("end") or ""
        if start.endswith("-01-01") and end.endswith("-09-30") and start[:4]==end[:4]:
            accession_folder = str(fact.get("source") or "").rpartition("/")[0]
            if re.search(r"/Archives/edgar/data/\d+/\d{18}$",accession_folder,re.I):
                quarter_dates[accession_folder]=end[:4]

    def add_source(source):
        url = source.get("url")
        if url not in catalog:
            return None
        if url not in sources:
            sources[url] = _citation(source)
        return url

    for i, page in enumerate(dossier["pages"], 1):
        if profile=="banks" and not (i==12 and model.get("valuation",{}).get("status")=="conditional"):
            # Bank accounts and industrial income statements do not share comparable
            # revenue/operating-profit definitions. Use approved bank receipts below.
            continue
        if i==6 and income_label and not dossier.get("comparison"):
            page = {**page, "columns":[income_label if c=="순이익" else c for c in page["columns"]]}
        refs = list(dict.fromkeys(u for s in page.get("sources", []) if (u := add_source(s))))
        if not refs:
            continue
        rows = page.get("rows", [])
        table_text = " / ".join(page.get("columns", [])) + "\n" + "\n".join(
            " / ".join(map(str, row)) for row in rows)
        key = f"P{i}"
        chart = page.get("chart", {})
        chart_decimals = 2 if chart.get("unit")=="달러" else 1
        chart_text = " | ".join(f"{k} {v:,.{chart_decimals}f} {chart.get('unit','')}"
                                for k,v in zip(chart.get("labels", []), chart.get("values", [])))
        body = [p for p in page["body"] if not p.startswith("Codex 원문 검토")]
        cards[key] = dict(text="\n".join([page["title"],page["headline"],*body,table_text,chart.get("title",""),chart_text]),
                          sources=refs)
        if "9개월" in cards[key]["text"]:
            years = {quarter_dates[u.rpartition("/")[0]] for u in refs if u.rpartition("/")[0] in quarter_dates}
            if years:
                cards[key]["text"]+="\n공시 누적 기간 " + ", ".join(y+"년 1~9월" for y in sorted(years))
        # These are complete original rows with their original units/period labels.
        candidate = _numbers_table(page, i, model.get("currency","USD"))
        if candidate:
            tables[key] = candidate
        if chart and 2 <= len(chart.get("labels", [])) <= 4 and chart.get("unit"):
            title = chart["title"]
            period = re.search(r"(20\d{2}년 조건부 추정)",table_text)
            if period and period[1] not in title:
                title += " · " + period[1]
            tables[key+"C"] = dict(title=title,columns=["항목",chart["unit"]],
                rows=[[k,f"{v:,.{chart_decimals}f}"] for k,v in zip(chart["labels"], chart["values"])])

    verified = _reviewed(investigations or {}, catalog)
    for i, row in enumerate(verified):
        src = catalog[row["source_id"]]
        ref = add_source(src)
        if ref:
            cards[f"F{i+1}"] = dict(text=row["claim"], sources=[ref], quote=row["quote"])
    recent = (model.get("history",{}).get("quarters") or [{}])[-1]
    if profile in SECTOR_ROWS:
        primary,primary_table=_sector_observations(profile,model.get("currency","USD"),recent.get("date"),
                                                   investigations,catalog,add_source)
        if profile=="banks":
            common,common_table=_bank_income(historical,evidence,catalog,model.get("currency","USD"),add_source)
            if common:
                cards["I"]=common
                if not primary:
                    tables["I"]=common_table
        if primary:
            cards["K"]=primary
            tables={"K":primary_table}
    metrics = {"operating_income":"영업이익","income":income_label or "공시에 표시된 순이익","revenue":"매출"}
    observable = next(((key,label) for key,label in metrics.items() if recent.get(key) is not None), None)
    if "P6" in cards and observable:
        _, label = observable
        cards["T"] = dict(text=f"편집부가 다음 공시에서 볼 조건 · {label} 회복 여부는 다음 단독 분기의 {label}을 "
                          f"같은 기준의 실적과 비교해 확인한다. 별도 입증되지 않은 고객·판매·금리 지표의 움직임만으로 "
                          f"{label}의 개선이나 악화를 추정하지 않는다.",sources=cards["P6"]["sources"])
    # Company descriptions can enter via a verbatim match in this job's saved filing.
    business = " ".join(str(evidence.get("business") or "").split())
    if business:
        for src in evidence.get("sources", []):
            passage = " ".join(str(src.get("text") or src.get("quote") or "").split())
            if len(passage) < 45:
                continue
            snippet = business[:850] if business[:850] in passage else passage[:850] if passage[:850] in business else ""
            if snippet and (ref := add_source(src)):
                cards["B"] = dict(text=snippet, sources=[ref])
                break
    if not cards:
        raise InsufficientEvidence("기준일까지 검증된 기업 원문이 없어 기사를 발행할 수 없습니다.")
    hard_fail = any(c.get("status") in {"fail","failed","error","rejected"} for c in dossier["publication_checks"])
    val = model.get("valuation",{})
    if val.get("status") not in {"conditional","available"} or hard_fail:
        reason = str(val.get("reason",""))
        sentence = "현재 자료만으로는 주당가치의 범위를 제시하기 어렵다."
        if hard_fail:
            sentence = "기초 자료의 숫자가 서로 맞지 않아 주당가치의 범위를 제시하기 어렵다."
        elif "기준기간 불일치" in reason:
            sentence = "가치평가에 쓰는 수치의 기준 기간이 달라 주당가치의 범위를 제시하기 어렵다."
        elif " · " in reason:
            missing = [METRICS[k] for k in reason.split(" · ",1)[1].split(", ") if k in METRICS]
            if missing:
                sentence = "주당가치의 범위를 좁히려면 " + " 및 ".join(missing[:2]) + "의 근거가 더 필요하다."
        elif "0 이하" in reason:
            sentence = "이익과 배수 또는 주식수를 이 평가 방식에 적용할 조건이 충족되지 않아 주당가치의 범위를 제시하기 어렵다."
        cards["L"] = dict(text=sentence, reason=reason, sources=[])
    return cards, tables, sources, dossier.get("publication_checks", checks)


def _validate_draft(draft, cards, tables, as_of, valuation=None):
    fields = (draft.get("headline"),draft.get("lead"),*(draft.get("paragraphs") or []))
    partial = _partial_coverage(cards,tables)
    if not (3 if partial else 5) <= len(fields) <= 9:
        raise ValueError("제목·리드·근거가 있는 본문을 분리하세요. 자료가 충분한 기사는 본문 3~7문단입니다.")
    if not all(isinstance(b,dict) and isinstance(b.get("text"),str) and b["text"].strip()
               and isinstance(b.get("cards"),list) and b["cards"] for b in fields):
        raise ValueError("제목·리드·각 문단에 text와 실제 근거 cards가 필요합니다.")
    texts, used = [], []
    for index, field in enumerate(fields):
        text = " ".join(field["text"].split())
        ids = field["cards"]
        if any(not isinstance(c,str) or c not in cards for c in ids):
            raise _DraftIssue(index,"존재하지 않는 근거 카드가 있습니다.")
        support = _numbers(as_of).union(*(_support_numbers(cards[c]) for c in ids))
        originals = "\n".join(cards[c]["text"] for c in ids)
        numeric_text = PER_UNIT.sub(lambda m:_unit_one(m,originals),text)
        for match in CURRENT_PER.finditer(text):
            if valuation is None:
                continue
            prefix=re.split(r"[.!?]\s+",text[:match.start()])[-1].strip()
            if prefix and prefix not in {"이 회사의","회사의",valuation.get("ticker","")+"의",valuation.get("ticker","")}:
                continue
            stated=Decimal(match[1].replace(",",""))
            expected=valuation.get("multiple")
            if not expected or abs(stated-Decimal(expected.rstrip("배").replace(",","")))>Decimal(".5").scaleb(stated.as_tuple().exponent):
                raise _DraftIssue(index,f"{as_of} 종가 기준 후행 PER와 일치하지 않습니다. 과거·예상 배수라면 별도의 기준일과 산식을 밝히세요.")
        if re.search(r"전년|지난해\s*같은|year[- ](?:over[- ]year|on[- ]year|ago)|YoY|same (?:quarter|period) last year",originals,re.I):
            numeric_text = YEAR_AGO.sub("전년",numeric_text)
        extra = _numbers(numeric_text) - support
        if extra:
            sentence = next((s for s in re.split(r"(?<=[다요])\.\s*",numeric_text) if _numbers(s)&extra),numeric_text)
            raise _DraftIssue(index,"근거 카드 " + ", ".join(ids) + "에서 재현할 수 없는 숫자 " +
                             ", ".join(str(v) for v in sorted(extra)) + " · 문제 문장 “"+sentence[:220]+
                             "”. 적절한 근거 카드를 추가하거나 검증된 값·기간·단위를 사용하세요.")
        if re.search(r"https?://|\[(?:[FP]\d+|\d+)\]|(?:Codex|A2[234]|S41)\b",text,re.I):
            raise _DraftIssue(index,"독자 기사에 내부 역할명이나 출처 식별자가 노출됐습니다.")
        if MILLIONS.search(text):
            raise _DraftIssue(index,"본문의 큰 금액은 억·만으로 정확히 환산하세요. 예시 " +
                             _money_words(MILLIONS.search(text)) + ". 적자·순유출은 문장으로 설명하세요.")
        if re.search(r"확인\s*불가|관찰\s*판단|상향할\s*근거|산출을?\s*보류",text):
            raise _DraftIssue(index,"내부 판정 문구를 빼고 고객의 지급일이나 손익이 실제로 어떻게 달라지는지 서술하세요.")
        texts.append(text)
        used.extend(ids)
    if len(texts[0]) > 65 or len(set(texts)) != len(texts):
        raise ValueError("간결한 단일 제목을 쓰고 중복 단락을 제거하세요.")
    if _headline_figures(texts[0]).intersection(_headline_figures(" ".join(texts[1:]))):
        raise _DraftIssue(0,"제목의 핵심 숫자를 본문에서 반복했습니다. 제목을 금액 없이 지으세요.")
    length = sum(map(len,texts[1:]))
    minimum = min(120 if partial else 800, sum(len(c["text"]) for c in cards.values())//2)
    if length > 1730 or length < minimum:
        raise ValueError(f"리드와 본문이 {length}자입니다. 증거가 충분하면 1,200~1,500자로 편집하세요.")
    table_id = draft.get("table_id")
    if tables and (not isinstance(table_id,str) or table_id not in tables):
        raise ValueError("제공된 표 식별자 중 하나를 고르세요.")
    if tables:
        used.append(table_id.removesuffix("C"))
    return texts, list(dict.fromkeys(used)), tables.get(table_id, {"title":"","columns":[],"rows":[]})


def _partial_coverage(cards, tables):
    return "L" in cards and sum(k.startswith("F") or k=="B" for k in cards)<=2 and len(tables)<=1


def _pieces(draft):
    return [draft["headline"],draft["lead"],*draft["paragraphs"]]


def _patch(draft, changes):
    """Apply only specifically identified replacements, retaining every other byte of copy."""
    parts = _pieces(draft)
    indices = set()
    for change in changes:
        idx, new = change["index"], change["replacement"]
        if type(idx) is not int or not 0<=idx<len(parts) or idx in indices:
            raise ValueError("교정 위치가 잘못되었거나 중복됐습니다.")
        if not isinstance(new,dict) or not isinstance(new.get("text"),str) or not new["text"].strip() or not isinstance(new.get("cards"),list):
            raise ValueError("교정할 문단의 완성 원고와 근거 카드가 필요합니다.")
        parts[idx] = {"text":new["text"],"cards":new["cards"]}
        indices.add(idx)
    return {**draft,"headline":parts[0],"lead":parts[1],"paragraphs":parts[2:]}


def _with_limit(draft, cards):
    if "L" not in cards or not isinstance(draft.get("paragraphs"),list) or not draft["paragraphs"]:
        return draft
    if any(isinstance(p,dict) and "L" in p.get("cards",[]) and re.search("주당|가치평가",str(p.get("text","")))
           for p in _pieces(draft)):
        return draft
    last = draft["paragraphs"][-1]
    if not isinstance(last,dict) or not isinstance(last.get("text"),str) or not isinstance(last.get("cards"),list):
        return draft
    replacement = {"text":last["text"].rstrip()+" "+cards["L"]["text"],"cards":list(dict.fromkeys([*last["cards"],"L"]))}
    return _patch(draft,[dict(index=len(_pieces(draft))-1,replacement=replacement)])


def _estimate_note(evidence):
    cutoff=evidence["as_of"]
    for row in sorted(evidence.get("consensus",[]),key=lambda r:r.get("year",0)):
        if not row.get("asof") or str(row["asof"])[:10]>cutoff:
            continue
        records,sources=_consensus_revenue_comparison(row,cutoff)
        if records:
            targets={r[0] for r in records}
            values=" / ".join(f"{r[4]} {r[1]} {r[2]} ({r[3]}{', '+r[0] if len(targets)>1 else ''})" for r in records)
            period=row.get("period_label") or str(row["year"])
            return f"{period} 예상 매출 대조. {values}. {records[0][5]}",sources
    return "",[]


def valuation_dateline(evidence):
    from diligence_financials import check_multiple
    row=evidence.get("valuation_as_of") or {}
    if row.get("per") is None or row.get("quarter_close") is None or not evidence.get("as_of"):
        return {}
    per=check_multiple(row,"per",evidence["as_of"])
    if per["value"] is None or not per["start"]:
        return {}
    return dict(ticker=evidence.get("company",{}).get("ticker",""),price=f'{row["quarter_close"]:,.2f} USD',close=row["price_date"],multiple=f'{per["value"]:,.2f}배',
                start=per["start"],end=per["period"],filed=per["filed"],source=per["source"],price_source=row.get("price_source",""))


def prepare_article(item, evidence, investigations, model, checks, role_log, revision=None):
    cards, tables, sources, audited_checks = _packet(item,evidence,investigations,model,checks,role_log)
    name = item.get("name") or item["ticker"]
    as_of = evidence["as_of"]
    valuation=valuation_dateline(evidence)
    # Use the skill contents at execution time; codex_bridge isolates each subprocess.
    instructions = SKILL_FILE.read_text(encoding="utf-8")
    payload = dict(company={"name":name,"ticker":item["ticker"]},as_of=as_of,sector=model.get("profile_name"),
                   evidence={k:{"text":MILLIONS.sub(_money_words,v["text"])} for k,v in cards.items()},tables=tables,
                   withheld=any(c.get("status")=="fail" for c in audited_checks),
                   sparse_evidence=_partial_coverage(cards,tables))
    correction = str(revision or "")
    last_error = ""
    draft = None
    needs_writer = True
    index = None
    edits = []
    for attempt in range(3):
        task = (instructions + "\n신문 편집 데스크용 입력이다. 카드가 말하는 사실과 가정만 사용한다. 자료가 없는 가설은 관찰 조건으로만 쓴다. "
                "판매·생산·출하, 공제 인식·회수, 이자손익·현금, 반복매출·매출을 엄밀히 구분한다. "
                "PER를 쓰면 기사 기준 거래일 종가와 실적 TTM 종료일을 밝히고, 예상 이익을 사용한 수치는 회계연도와 선행 PER로 표기한다. "
                "시점과 정확한 금액을 유지한다. 표의 백만 달러는 본문에서 직관적인 억·만 달러로 정확히 환산한다. "
                "전문용어·법 조항명은 풀어 쓴다. 실제 기사 본문에는 리드 1개와 서술형 단락 4~6개만 둔다. "
                "sparse_evidence면 1~3문단의 짧은 기사로 쓰고 확인된 결과와 후속 공시에서 볼 항목에 집중한다. "
                "각 문단은 그 문단의 사실·숫자를 담은 카드만 지정한다. 공시 문구를 인용부호로 꾸미지 않는다. "
                "표는 짧고 기간·단위가 명확한 수치 위주의 선택지 하나를 고른다. sources/URL은 쓰지 않는다. "
                'JSON 스키마 {"headline":{"text":"...","cards":["P1"]},"lead":{"text":"...","cards":["..."]},'
                '"paragraphs":[{"text":"...","cards":["..."]}],"table_id":"선택지 키 또는 빈 문자열"}.\n'
                + json.dumps(payload,ensure_ascii=False))
        if correction:
            task += "\n수정 지시 " + correction
        try:
            if needs_writer and index is not None:
                task += (f"\n전체 기사 중 위치 {index} 한 곳만 고치세요. "
                         '이전 원고의 다른 부분은 프로그램이 보존합니다. {"text":"완성한 문단","cards":["P..."]}만 응답하세요.')
                answer = run_agent("A24 한국 경제신문 문단 교정 기자",task,live=False,timeout=600)
                if isinstance(answer,dict) and "headline" in answer:
                    answer = _pieces(answer)[index]
                change = dict(index=index,reason=last_error,replacement=answer)
                draft = _patch(draft,[change])
                edits.append(change)
            elif needs_writer:
                draft = run_agent("A24 한국 경제신문 기업분석 기자",task,live=False,timeout=600)
            if not isinstance(draft,dict):
                raise ValueError("기사 객체가 없습니다.")
            draft = _with_limit(draft,cards)
            texts, used, table = _validate_draft(draft,cards,tables,as_of,valuation)
            pairs = [dict(index=i,text=p["text"],cards=p["cards"])
                     for i,p in enumerate(_pieces(draft))]
            audit = run_agent("기사 원문·수치 독립 대조 편집자",
                "제목·리드·각 문단의 cards ID를 evidence에서 찾아 그 항목이 인용한 카드만으로 대조하세요. "
                "교정 시 다른 카드가 근거라면 교정본에 해당 ID를 명시하세요. 외부 지식은 근거로 쓰지 않습니다. "
                "기간·지표·단위·부호·회사·사실/가정·인과·경쟁사 고유명사와 마지막 반증 조건을 확인하세요. "
                "공시된 생산량을 판매량으로, 원가차감 정부보조금을 전액 특정 세액공제로, 단순 계산을 공시 지표로 바꾸면 반려하세요. "
                "기업의 고객·제품, 확인된 실적, 가치 또는 산출 한계, 관찰할 사건이 기사에서 읽히는지 확인하세요. "
                "기사가 실제 수금액·원금 회수액·순현금 등을 주장하지 않았다면 그런 미공개 세부 항목을 누락으로 반려하지 마세요. "
                "확인된 업종 지표에 기반한 짧은 기사도 승인할 수 있습니다. 실제로 근거를 넘어선 주장은 삭제하거나 조건문으로 고칠 구절을 지목하세요. "
                "가능한 시나리오를 단정하지 않는 조건문과 일상어 풀이는 허용하세요. 중요한 오류·근거 없는 사실만 반려합니다. "
                "반려할 때 문제가 있는 위치별로 그 위치만 교체할 한국어 완성 문단과 바른 카드 ID를 제시하세요. "
                "한 문장만 틀렸으면 나머지 문장을 보존하고 그 주장만 삭제·정정하세요. 선언한 증거로 입증되는 문장은 그대로 둡니다. "
                'JSON {"supported":true,"problems":[]} 또는 {"supported":false,"problems":[{"index":2,"reason":"사유",'
                '"replacement":{"text":"완성한 문단","cards":["P1"]}}]}.\n'
                +json.dumps({"article":pairs,"evidence":{k:v["text"] for k,v in cards.items()}},
                            ensure_ascii=False,separators=(",",":")),live=False,timeout=600)
            if not isinstance(audit,dict) or audit.get("supported") is not True or audit.get("problems") != []:
                reasons = audit.get("problems",[]) if isinstance(audit,dict) else []
                last_error = "원문 대조 반려 · "+" / ".join(str(s.get("reason") if isinstance(s,dict) else s)[:240] for s in reasons[:8])
                if isinstance(reasons,list) and reasons and all(isinstance(s,dict) and "index" in s and "replacement" in s for s in reasons):
                    draft = _patch(draft,reasons)
                    edits.extend(reasons)
                # Incomplete audit output cannot change copy. A fresh independent pass
                # evaluates the retained (possibly corrected) article and its anchors.
                needs_writer = False
                index = None
                continue
            trace = {"headline":draft["headline"],"lead":draft["lead"],"paragraphs":draft["paragraphs"],
                     "table_id":draft["table_id"],"cards":{
                         k:{**cards[k],"sources":[sources[u] for u in cards[k]["sources"]]} for k in used
                     },"semantic_verdict":audit,"edits":edits}
            estimate_note,estimate_sources=_estimate_note(evidence)
            footnotes=_footnotes(used,cards,sources," ".join(texts))
            if estimate_note:
                trace["estimate_comparison"]={"text":estimate_note,"sources":estimate_sources}
                footnotes=list({s["url"]:s for s in [*footnotes,*estimate_sources]}.values())
            return dict(edition="newspaper",ticker=item["ticker"],name=name,as_of=as_of,
                        headline=texts[0],lead=texts[1],paragraphs=texts[2:],table=table,
                        sources=footnotes,estimate_note=estimate_note,valuation_dateline=valuation,
                        article_audit=trace,publication_checks=audited_checks)
        except (KeyError,TypeError,ValueError) as exc:
            last_error = str(exc)
            index = exc.index if isinstance(exc,_DraftIssue) else None
            needs_writer = True
            correction = "\n".join(x for x in [str(revision or ""), last_error,
                    "반려된 문장 전체가 없어도 판단을 설명할 수 있으면 그 문장과 숫자는 삭제하세요. "
                    "꼭 필요한 핵심 수치만 같은 기간·단위·지표를 보여주는 원장 카드에 연결하세요. "
                    "반려된 주장을 표현만 바꿔 반복하지 마세요. 승인 가능한 다른 문단은 그대로 유지하세요.",
                    "앞선 초안 " + json.dumps(draft,ensure_ascii=False)] if x)
    raise ValueError("신문 기사 근거 검증을 통과하지 못했습니다. " + last_error)
