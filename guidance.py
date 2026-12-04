"""Keep explicitly dated company-issued forward guidance separate from forecasts."""
import json
import re
import sqlite3
from functools import lru_cache
from pathlib import Path
from urllib.parse import urljoin,urlparse

from bs4 import BeautifulSoup

SOURCES=Path(__file__).parent/"data"/"guidance_verified.json"
ORDINAL={"first":1,"second":2,"third":3,"fourth":4}
HORIZON=r"(?:(?P<ord>first|second|third|fourth)\s+quarter\s+(?:of\s+)?(?:fiscal(?:\s+year)?\s+)?(?P<qy>20\d\d)|Q(?P<q>[1-4])\s*(?:FY\s*)?(?P<cy>20\d\d)|(?:full[- ]year|fiscal year)\s+(?P<fy>20\d\d))"
UNITS={"billion":1e9,"million":1e6}
DOLLAR_CURRENCIES={"USD","CAD","AUD","NZD","SGD","HKD"}
SUBSCOPE=r"\b(?:segment|organic|constant.currency|run.rate|division|region(?:al)?|geograph(?:ic|ical)|international|domestic|north america|united states|U\.S\.|europe(?:an)?|asia|china|EMEA|APAC|Americas|business unit|product revenue|service revenue)\b"
PARSER_VERSION=6
HTML_PARSER_VERSION=7
BLOCKS=("div","p","li","h1","h2","h3","h4","section","table")
GAAP_TOKEN=r"\b(?:non[-‐‑– ]gaap|gaap|adjusted)\b"
PERIOD_TEXT=(r"(?:(?:fiscal\s+)?(first|second|third|fourth) quarter(?: of)?(?: fiscal(?: year)?)?\s+(20\d\d)"
             r"|Q([1-4])\s+(?:FY\s*(\d{2}(?:\d{2})?)|(20\d\d))"
             r"|(?:full[- ](?:fiscal )?year(?:\s+(?:of\s+)?(?:FY|fiscal(?: year)?))?|fiscal year|FY)\s*(\d{2}(?:\d{2})?)"
             r"|fiscal (20\d\d) guidance for the full year)\b")
HORIZON_PATTERN=re.compile(PERIOD_TEXT,re.I)
NUMBER=r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
ENDPOINT=rf"(US\$|USD\s*|\$|€)?\s*([+-]?{NUMBER})\s*(billion|million|%)?"
BOUNDS=re.compile(rf"(?:approximately\s+|about\s+|between\s+)?{ENDPOINT}(?:\s*(?:to|and|[-–—])\s*{ENDPOINT})?",re.I)


def _filestored(ticker,folder):
    from market_data import _read_json
    verified=json.loads(SOURCES.read_bytes()).get(ticker,[]) if SOURCES.is_file() else []
    collected=_read_json(Path(folder)/"guidance.json").get("rows",[])
    return [*(dict(r,date_basis="공시 제출일",filed=r.get("filed",r["announced"])) for r in collected),
            *(dict(r,date_basis="원문 발표일") for r in verified)]


def _series(row):
    return row["metric"],row["period"],row["basis"],row.get("scope","company")


def events_in_window(rows,start,end):
    for r in rows:
        if not r.get("source") or not start<=r.get("filed",r.get("announced",""))<=end:continue
        evidence=r.get("quote","")
        if evidence and r.get("metric")!="cash_runway" and not r.get("context_quote") and not (
            _EXPLICIT.search(evidence) or _REVISION.search(evidence)):continue
        if evidence and r.get("low") is None and r.get("action")!="withdrawn":
            cruise=_CRUISE_YOY.search(evidence)
            if cruise and (r.get("context_quote") or _EXPLICIT.search(evidence)):
                metric="net_yield_growth" if cruise[1].lower().startswith("net yield") else "cruise_unit_cost_growth"
                pct=float(cruise[4])*(-1 if cruise[3].lower()=="down" else 1)
                basis="고정환율" if cruise[2] else "회사 기준"
                if re.search(r"after (?:reflecting|adjusting|excluding)",evidence,re.I):basis+=" · 추가 조정"
                scope="company" if r.get("scope","company").lower() in ("constant currency","company") else r["scope"]
                r=dict(r,metric=metric,scope=scope,basis=basis,low=pct,high=pct,unit="percent")
        yield r if "date_basis" in r else dict(r,date_basis="공시 제출일",filed=r["announced"])


def history(ticker,folder,asof=None):
    from insider_snapshot import window
    from market_data import _read_json
    start,end=window(asof)
    folder=Path(folder)
    store=folder.parent/"guidance_history.sqlite3"
    reviewed=set()
    events=[]
    if store.exists():
        with sqlite3.connect(store.resolve().as_uri()+"?mode=ro",uri=True,timeout=5) as db:
            rows=db.execute("SELECT url,claims FROM documents WHERE cik=? AND filed BETWEEN ? AND ? AND version>=4",
                            (folder.name,start,end))
            for url,claims in rows:
                reviewed.add(url)
                if claims:events.extend(json.loads(claims))
    raw=_read_json(folder/"guidance.json")
    # Older per-company rows still supply original links for releases without stored text.
    dedup={}
    for r in events_in_window([*_filestored(ticker,folder),*events],start,end):
        key=(_series(r),r["announced"],r.get("action","issued"),r.get("low"),r.get("high"),
             r.get("quote","") if r.get("low") is None else "")
        if key not in dedup or r.get("quote"):
            dedup[key]=r
    result=sorted(dedup.values(),key=lambda r:(r["announced"],r.get("accepted",""),r.get("accession",""),r["period"]),reverse=True)
    previous={}
    for index in range(len(result)-1,-1,-1):
        row=dict(result[index])
        result[index]=row
        key=(_series(row),row.get("currency"),row.get("unit"))
        prior=previous.get(key)
        if row.get("action")=="withdrawn":
            for covered in list(previous):
                series=covered[0]
                if series[1]==row["period"] and series[3]==row.get("scope","company") and row["metric"] in ("outlook",series[0]):
                    previous.pop(covered)
            continue
        if row.get("low") is None or row.get("high") is None:continue
        if prior and prior["announced"]!=row["announced"] and row.get("action","issued")=="issued":
            old=(prior["low"],prior["high"]);new=(row["low"],row["high"])
            if new==old:action="maintained"
            elif all(a>=b for a,b in zip(new,old)):action="raised"
            elif all(a<=b for a,b in zip(new,old)):action="lowered"
            else:action="revised"
            row.update(action=action,comparison_source=prior["source"],previous_announced=prior["announced"],
                       previous_low=old[0],previous_high=old[1])
        previous[key]=row
    for r in raw.get("reviewed",{}).values():
        if start<=r.get("date","")<=end and (r.get("parser_version") or 0)>=4:
            reviewed.update(r.get("documents") or ([r["source"]] if r.get("source") else []))
    return dict(rows=result,reviewed_documents=len(reviewed),failed_documents=len(raw.get("failures",{})),
                status="원문 재시도 중" if raw.get("failures") else "부분 검토" if reviewed or result else "검토 대기",
                period_start=start,period_end=end)


def read(ticker,folder,events=None):
    # Historical charts keep one current numeric range per period. The timeline retains revisions and withdrawals.
    current={}
    for r in reversed(events if events is not None else history(ticker,folder)["rows"]):
        key=_series(r)
        if r.get("action")=="withdrawn":
            for previous in list(current):
                if previous[1]==r["period"] and previous[3]==r.get("scope","company") and r["metric"] in ("outlook",previous[0]):
                    del current[previous]
        elif isinstance(r.get("low"),(float,int)) or isinstance(r.get("target"),(float,int)):
            current[key]=r
        elif r.get("action") in ("raised","lowered","revised") and key in current and current[key]["announced"]<r["announced"]:
            current.pop(key)
    return sorted(current.values(),key=lambda r:(r["announced"],r["period"],r["metric"]),reverse=True)


def _inline_revenue(lines,filed,url,issuer_names,report_currency):
    rows=[]
    currency={"$":report_currency if report_currency in DOLLAR_CURRENCIES else None,"€":"EUR","US$":"USD"}
    # Only explicitly prospective statements that identify both the fiscal horizon and the metric.
    for paragraph in lines:
        paragraph=" ".join(paragraph.split())
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])",paragraph):
            period=re.search(HORIZON,sentence,re.I)
            if not period or len(sentence)>750: continue
            if not re.search(r"\b(?:expects?|anticipates?|guidance|outlook|is expected)\b",sentence,re.I): continue
            # Directional growth, geographic mix, segment sales and annualized run rates
            # cannot be compared with consolidated reporting currency revenue.
            if re.search(SUBSCOPE,sentence,re.I) or re.search(r"\b(?:adjusted revenue|pro forma|addressable market|industry revenue|market revenue|customers? expect)\b",sentence,re.I): continue
            match=re.search(r"\b(?:(?:total|consolidated)\s+)?(?:net\s+sales|revenue[s]?)\s+(?:is\s+expected\s+to\s+be\s+|to\s+be\s+|of\s+|between\s+)?(?:approximately\s+|between\s+|around\s+)?(US\$|\$|€)\s*([\d,.]+)\s*(billion|million)?\s*(?:(?:and|to|[-–])\s*(?:US\$|\$|€)?\s*([\d,.]+)\s*(billion|million)|,?\s*(?:plus\s+or\s+minus|\+/-|±)\s*([\d.]+)\s*%)?",sentence,re.I)
            if not match:continue
            if issuer_names and not re.search(r"\b(?:we|our|company|"+'|'.join(re.escape(n) for n in issuer_names if n)+r")\b",sentence[:match.start()],re.I):
                continue
            curr,v1,u1,v2,u2,delta=match.groups()
            curr=curr.upper()
            if not (u1 or u2) or not currency[curr]:continue
            # Avoid mistaking a midpoint with unsupported trailing bounds for a point target.
            if re.match(r"\s*[,;]?\s*(?:and|to|[-–]|\+/-|±|plus or minus)",sentence[match.end():],re.I):continue
            if re.search(r"\b(?:prior|previous|last year|previously|exceed|at least|at most|more than|less than)\b",sentence[:match.end()],re.I):continue
            value=float(v1.replace(",","").strip("."))*UNITS[(u1 or u2).lower()]
            high=float(v2.replace(",","").strip("."))*UNITS[u2.lower()] if v2 else value
            low=value
            if delta:
                low=value*(1-float(delta)/100);high=value*(1+float(delta)/100)
            year=int(period["qy"] or period["cy"] or period["fy"])
            q=period["q"] or ORDINAL.get((period["ord"] or "").lower())
            if not low<=high or not 0<low or not int(filed[:4])-1<=year<=int(filed[:4])+8:continue
            rows.append(dict(metric="revenue",period=f"FY{year}"+(f" Q{q}" if q else ""),fiscal_year=year,
                             frequency="quarter" if q else "year",low=low,high=high,unit="currency",currency=currency[curr],
                             basis="company",scope="company",announced=filed,source=url,quote=sentence))
    return rows


def _period(text,filed):
    matches=list(HORIZON_PATTERN.finditer(text))
    if len(matches)!=1:return None
    ordinal,year,q,short,full,annual,year_alt=matches[0].groups()
    y=int(year or short or full or annual or year_alt)
    if y<100:
        if not re.search(r"\bFY\s*\d",matches[0][0],re.I):return None
        y+=2000
    if not int(filed[:4])-1<=y<=int(filed[:4])+8:return None
    number=int(q) if q else ORDINAL.get((ordinal or "").lower())
    return dict(period=f"FY{y}"+(f" Q{number}" if number else ""),fiscal_year=y,frequency="quarter" if number else "year")


def _metric(label,issuer_names):
    basis=re.search(GAAP_TOKEN,label,re.I)
    basis=("GAAP" if basis[0].lower()=="gaap" else "non-GAAP") if basis else "company"
    name=re.sub(GAAP_TOKEN,"",label,flags=re.I).lower()
    name=" ".join(re.sub(r"\b(?:consolidated|diluted)\b","",name).strip(" ,").split())
    name=name.strip(" ,")
    if " attributable to " in name:
        name,owner=name.split(" attributable to ",1)
        if not (owner=="common stockholders" or any(re.match(rf"{re.escape(n.lower())}(?:\s+common stockholders)?$",owner) for n in issuer_names if n)):
            return None
    if re.fullmatch(r"(?:(?:total|net) )*(?:revenues?|sales)(?: growth)?",name):
        return ("revenue_growth" if name.endswith("growth") else "revenue",basis)
    keys={"operating margin":"operating_margin","gross margin":"gross_margin","operating income":"operating_income",
          "income from operations":"operating_income","operating loss":"operating_income","loss from operations":"operating_income",
          "net income":"net_income","net loss":"net_income","earnings per share":"eps","net income per share":"eps",
          "loss per share":"eps","net loss per share":"eps","eps":"eps","capital expenditures":"capex",
          "capital spending":"capex","free cash flow":"free_cash_flow","adjusted ebitda":"ebitda","ebitda":"ebitda",
          "operating expenses":"operating_expenses","shipments":"shipments","deliveries":"deliveries","units sold":"units_sold",
          "occupancy":"occupancy","net yield":"net_yield","net yields":"net_yield"}
    return (keys[name],basis) if name in keys else None


def _amount(label,value,period,filed,url,issuer_names,report_currency,negative=False):
    metric_basis=_metric(label,issuer_names)
    if not metric_basis:return None
    metric,basis=metric_basis
    # Explanations can include unrelated adjustments, share counts and prior guidance.
    value=re.split(r",\s+(?=representing|using|including|exceeding|versus|reflecting|compared|primarily|up from|down from)",value,1,flags=re.I)[0]
    value=re.sub(r"\s+(?:year[- ]over[- ]year|in 20\d\d)\b[.; ]*$","",value,flags=re.I).rstrip(" .;")
    match=BOUNDS.fullmatch(value.strip())
    if not match:return None
    c1,v1,u1,c2,v2,u2=match.groups()
    u1=(u1 or u2 or "").lower();u2=(u2 or u1).lower()
    units={"USD":"USD","US$":"USD","$":report_currency if report_currency in DOLLAR_CURRENCIES else None,"€":"EUR"}
    currencies=[units.get(x.strip().upper()) for x in (c1,c2) if x]
    currency=currencies[0] if currencies else report_currency
    if currencies and (not currency or any(c!=currency for c in currencies)):return None
    if metric in ("revenue_growth","operating_margin","gross_margin"):
        if u1!="%" or u2!="%" or currencies:return None
        unit="percent";factor=1
    elif metric=="eps":
        if u1 or u2 or not currencies:return None
        unit="currency_per_share";factor=1
    else:
        if not currencies or u1!=u2 or u1 not in UNITS:return None
        unit="currency";factor=UNITS[u1]
    lo,hi=[float(v.replace(",",""))*factor for v in (v1,v2 or v1)]
    if negative or re.search(r"\bloss\b",label,re.I):
        if lo>=0 and hi>=0:lo,hi=sorted((-lo,-hi))
    if lo>hi or (metric=="revenue" and lo<0):return None
    return dict(**period,metric=metric,low=lo,high=hi,unit=unit,currency=currency,basis=basis,scope="company",announced=filed,source=url)


def _bullet(line,period,filed,url,issuer_names,report_currency):
    line=re.sub(r"^[•●▪*]\s*","",line).strip()
    line=re.split(r";\s*(?:and\b)?|(?<=[.!?])\s+(?=[A-Z])",line,1)[0]
    parts=re.fullmatch(r"(.+?)\s+(in the range of|of|to be|to (?:decline|decrease|grow|increase) by)\s+(.+)",line,re.I)
    if not parts:return None
    label,link,value=parts.groups();link=link.lower()
    if link.endswith(" by"):
        label+=" growth"
    return _amount(label,value,period,filed,url,issuer_names,report_currency,negative=link in ("to decline by","to decrease by"))


def _grid(row):
    pos=0;cells=[]
    for cell in row.find_all(["th","td"],recursive=False):
        if cell.get("rowspan","1")!="1":return []
        try: end=pos+int(cell.get("colspan",1))
        except (TypeError,ValueError):return []
        if not pos<end<=200:return []
        cells.append((pos,end," ".join(" ".join(cell.stripped_strings).split())))
        pos=end
    return cells


def _table_rows(table,filed,url,issuer_names,report_currency):
    headers=[];rows=[]
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:continue
        cells=_grid(tr)
        if not cells:
            headers=[];continue
        if any(re.search(r"\b(?:guidance|outlook)\b",v,re.I) for _,_,v in cells):
            headers=[]
            for left,right,v in cells:
                if not re.fullmatch(PERIOD_TEXT+r"\s+(?:(?:current|updated)\s+)?(?:guidance|outlook)",v,re.I):continue
                p=_period(v,filed)
                if p:headers.append((left,right,p,v))
            continue
        if not headers:continue
        before=min(h[0] for h in headers)
        label=" ".join(v for _,r,v in cells if r<=before and v)
        if not _metric(label,issuer_names):continue
        for left,right,period,heading in headers:
            v=" ".join(v for l,r,v in cells if l>=left and r<=right and v)
            found=_amount(label,v,period,filed,url,issuer_names,report_currency)
            if found:rows.append(dict(found,quote=label+" "+v,context_quote=heading))
    return rows


def parse_release(raw,filed,url,issuer_names=(),report_currency="USD",fiscal_year_end=""):
    soup=BeautifulSoup(raw,"html.parser")
    for node in soup(["style","script"]):node.decompose()
    lines=[];rows=[];period=None;heading="";note=None;outlook=0;framework=False
    for node in soup.find_all(BLOCKS):
        if node.find_parent("table"):continue
        if node.name=="table":
            if outlook:rows.extend(_table_rows(node,filed,url,issuer_names,report_currency))
            period=None;outlook=0;framework=False;continue
        if node.find(BLOCKS):continue
        line=" ".join(" ".join(node.stripped_strings).split())
        if not line:continue
        lines.append(line)
        first=re.split(r"(?<=[.!?])\s+(?=[A-Z])",line,1)[0]
        outlook=max(0,outlook-1)
        if (re.search(SUBSCOPE,first,re.I) or re.search(r"\b(?:previous|prior)\b",first,re.I)) and re.search(r"guidance|outlook",first,re.I):
            outlook=0
        elif re.fullmatch(r"(?:financial|business) (?:guidance|outlook)",first,re.I) or (
            "following guidance for" in first.lower() and not re.search(r"segment|business unit|division|previous|former",first,re.I)
            and any(re.match(rf"{re.escape(n)}\b",first,re.I) for n in (*issuer_names,"the company","we") if n)):
            outlook=5
        company_heading=re.fullmatch(r"For (?:the )?[^,:]+,\s*(?:we|the company) (?:expect|expects|anticipate|anticipates)\s*:",first,re.I)
        company_annual=re.fullmatch(r"(?:the company|we) (?:introduces?|provides?) the following fiscal 20\d\d guidance for the full year[.:]?",first,re.I)
        if company_heading or company_annual:
            period=None if re.search(SUBSCOPE,first,re.I) else _period(first,filed)
            heading=first
            note="53주 회계연도" if re.search(r"\b53.week (?:fiscal )?year\b",line,re.I) else None
            framework=False;continue
        financial_frame=re.fullmatch(r"(20\d\d) Financial (?:Framework|Outlook)",line,re.I)
        if financial_frame and fiscal_year_end=="1231":
            period=_period("Fiscal year "+financial_frame[1],filed);heading=line;framework=True;note=None;continue
        if period and framework:
            explicit=re.match(r"^Revenue:\s*(?:the company|we) (?:now )?(?:expects?|anticipates?)\s+(.+)",line,re.I)
            if explicit and re.search(rf"\bin {period['fiscal_year']}\b",explicit[1]):
                found=_bullet(explicit[1],period,filed,url,issuer_names,report_currency)
                if found:rows.append(dict(found,quote=line,context_quote=heading))
            if not re.match(r"^[\w &,-]{2,45}:",line):framework=False;period=None
            continue
        if period and (node.name=="li" or re.match(r"^[•●▪*]",line)):
            found=_bullet(line,period,filed,url,issuer_names,report_currency)
            if found:
                if note:found["period_note"]=note
                rows.append(dict(found,quote=line,context_quote=heading))
            continue
        period=None
    rows.extend(_inline_revenue(lines,filed,url,issuer_names,report_currency))
    unique={};conflicting=set()
    for r in rows:
        key=r["period"],r["metric"],r["basis"]
        if key in unique and (unique[key]["low"],unique[key]["high"],unique[key]["currency"])!=(r["low"],r["high"],r["currency"]):
            conflicting.add(key)
        unique[key]=r
    return [r for key,r in unique.items() if key not in conflicting]


_SIGNAL=re.compile(r"\b(?:outlook|guidance|expects?|anticipates?|projects?|forecasts?|reaffirm\w*|reiterat\w*|withdraw\w*|suspend\w*)\b",re.I)
_DISCLAIMER=re.compile(r"forward.looking|safe.harbor|no assurance|no obligation|undue reliance|under no obligation|could differ materially|whether (?:we|the company)|may (?:fail|not)|analysts?['’]? (?:expect|forecast|estimat)|consensus|previously expected|previously (?:issued|announced) guidance (?:was|had)",re.I)
_ITEM=re.compile(r"\b(revenues?|(?:net )?sales|(?:diluted )?(?:earnings per share|eps)|(?:gross|operating) margins?|capital expenditures?|capital spending|free cash flow|(?:adjusted )?ebitda|operating expenses|production|deliveries|shipments|capacity|units sold|occupancy|net yields?)\b",re.I)
_REVISION=re.compile(r"\b(withdraw(?:s|n|ing)?|suspend(?:s|ed|ing)?|reaffirm(?:s|ed|ing)?|reiterat(?:e|es|ed|ing)|maintain(?:s|ed|ing)?|rais(?:e|es|ed|ing)|increas(?:e|es|ed|ing)|lower(?:s|ed|ing)?|reduc(?:e|es|ed|ing))\b.{0,55}?\b(?:guidance|outlook|forecast)\b",re.I)
_SCOPE=re.compile(r"\b([A-Z][\w&/-]*(?: [A-Z][\w&/-]*){0,4}) (?:[Ss]egment|[Dd]ivision|[Bb]usiness [Uu]nit)\b")
_CRUISE_YOY=re.compile(r"\b(net yields?|(?:adjusted )?cruise costs? excluding fuel per ALBD\d*)\s*(\(in constant currency\))?\s*(up|down)\s+(?:approximately\s+|about\s+)?(\d+(?:\.\d+)?)\s*(?:percent\b(?!age)|%)",re.I)
_EXPLICIT=re.compile(r"\b(?:expects?|anticipates?|forecasts?|projects?|expected to|anticipated to|projected to)\b",re.I)
_PAST_CONTEXT=re.compile(r"(?:\bresults?\b|\breported\b|\bprevious quarters?\b|\bpreviously provided\b|compared (?:with|to) (?:previous|prior))",re.I)
_RUNWAY=re.compile(r"\b(?:cash runway|sufficient to (?:fund|support|finance|meet|cover) (?:our |its |the |projected |planned |expected |current |anticipated )*(?:operations|operating (?:expenses|activities)|capital (?:requirements|expenditures)|cash (?:needs|requirements)))\b.{0,130}?\b(into|through|until|to at least)\s+((?:the )?(?:(?:first|second) half of |(?:first|second|third|fourth) quarter of |(?:early|mid|late)[ -])?20\d\d)\b",re.I)


def passage_events(blocks,filed,url,currency=None,accession=""):
    """Extract attributable statements and preserve their wording when bounds are ambiguous."""
    rows=[]
    context=None
    context_quote=""
    remaining=0
    scope="company"
    for block in blocks:
        if not isinstance(block,str):continue
        if not remaining:
            lower=block.lower()
            if not any(term in lower for term in ("outlook","guidance","expect","anticipat","project","forecast","reaffirm","withdraw","suspend","reiterat","cash runway","sufficient to fund")):continue
        line=" ".join(block.split()).strip(" •●▪*\ufffd")
        if not line or len(line)>6000:
            remaining=0
            continue
        if remaining:remaining-=1
        if not remaining and not _SIGNAL.search(line) and not ("cash runway" in line.lower() or "sufficient to fund" in line.lower()):continue
        if len(line)<110 and (re.search(r"(?:highlights|results|performance|capital allocation|safe harbor|reconciliation|conference call|prior (?:guidance|outlook))\s*[:.]?$",line,re.I) or
                (remaining and not _SIGNAL.search(line) and not re.search(r"[\d%:$]|^[•●▪*]",block) and len(line.split())<=6)):
            remaining=0
            context=None
            context_quote=""
            continue
        if len(line)<=340 and _SIGNAL.search(line) and not _DISCLAIMER.search(line) and not _PAST_CONTEXT.search(line):
            heading=_period(line,filed)
            if heading and (line.rstrip().endswith(":") or re.search("is as follows|following (?:guidance|outlook)",line,re.I) or
                            (len(line.split())<=14 and _ITEM.search(line) is None and re.search(r"(?:guidance|outlook)\s*[:.]?$",line,re.I))):
                context=heading;context_quote=line;remaining=12
                m=_SCOPE.search(line)
                scope=m[1]+" segment" if m else "company"
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])",line):
            if len(sentence)>1100 or _DISCLAIMER.search(sentence):continue
            runway=_RUNWAY.search(sentence)
            if runway and re.search(r"\bcash\b|\bliquidity\b",line,re.I):
                year=int(runway[2][-4:])
                if int(filed[:4])<=year<=int(filed[:4])+10:
                    rows.append(dict(period=" ".join(runway.group(1,2)),fiscal_year=None,frequency="long_term",
                                     metric="cash_runway",low=None,high=None,currency=None,unit="text",action="issued",basis="company",scope="company",
                                     announced=filed,source=url,accession=accession,quote=sentence))
                    continue
            signal=_SIGNAL.search(sentence)
            revision=_REVISION.search(sentence)
            metric=_ITEM.search(sentence)
            if re.search(r"\b(?:will|to) (?:report|release|announce|discuss|provide) (?:its |our )?(?:fiscal |first |second |third |fourth |quarterly |earnings |financial |results |20\d\d |guidance|outlook)",sentence,re.I):continue
            if re.search(r"\breports?\b.+\bresults\b",sentence,re.I) and re.search(r"\b(?:and|;)\b",sentence,re.I):continue
            if not metric and not revision:continue
            if not signal and not remaining:continue
            period=_period(sentence,filed) or (context if remaining else None)
            if not period:continue
            if not remaining and not revision and not re.search(r"\b(?:we|our|the company|management|[A-Z][\w&-]+(?: Inc\.)?)\s+(?:(?:now|currently|still)\s+)?(?:expects?|anticipates?|projects?|forecasts?)\b|\b(?:our|company.s) (?:guidance|outlook)\b",sentence):
                continue
            if re.search(r"\b(?:market|industry|consensus|customers?|analysts?)\s+(?:expects?|forecasts?|projects?)|(?:market|industry) (?:revenue|sales|growth)|\b(?:we|the company) (?:cannot|do(?:es)? not) (?:anticipate|expect) (?:that|to)",sentence,re.I):
                continue
            action="issued"
            if revision:
                verb=revision[1].lower()
                action=next(label for roots,label in [(("withdra","suspend"),"withdrawn"),(("reaffirm","reiterat","maintain"),"maintained"),(("rais","increas"),"raised"),(("lower","reduc"),"lowered")] if verb.startswith(roots))
            m=_SCOPE.search(sentence)
            target_scope=m[1]+" segment" if m else (scope if remaining else "company")
            if not m and re.search(SUBSCOPE,sentence,re.I):
                geography=re.search(r"\b(North America|South America|China|EMEA|APAC|Europe|domestic|international|organic|constant.currency)\b",sentence,re.I)
                if geography:target_scope=geography[0]
                elif re.search(r"\b(segment|division|product revenue|service revenue)\b",sentence,re.I):target_scope="세부 사업 원문 참조"
            name=metric[0].lower() if metric else "outlook"
            found=_metric(name,())
            key=(found[0] if found else name.replace(" ","_"))
            basis="non-GAAP" if re.search(r"non[- ]gaap|adjusted",sentence,re.I) else ("GAAP" if re.search(r"\bgaap\b",sentence,re.I) else "company")
            if len(_ITEM.findall(sentence))>1: key="outlook"
            if key=="revenue" and re.search(r"(?:revenues?|(?:net )?sales)\s+growth",sentence,re.I):key="revenue_growth"
            number=None
            if metric and key!="outlook" and action!="withdrawn":
                tail=sentence[metric.end():].strip()
                tail=re.sub(r"^(?:growth\s+)?(?:(?:is |are )?expected to (?:be|reach)|(?:to be )?(?:in the range of|between)|(?:to be|of|at)|guidance (?:of|to))\s+","",tail,flags=re.I)
                tail=re.sub(r"^(?:approximately|about|between|in the range of)\s+","",tail,flags=re.I)
                tail=re.split(r"\s+(?:for|during|in) (?:the |our )?(?:fiscal|full.year|[Qq][1-4]|(?:first|second|third|fourth) quarter)|,\s*(?:a|which|representing|or year.over.year|reflecting)\b",tail)[0].rstrip(" .;")
                pm=re.fullmatch(r"(\$[\d.,]+\s+(?:billion|million)),?\s*(?:plus or minus|\+/-|±)\s*([\d.]+)%",tail,re.I)
                number=_amount(name+(" growth" if key=="revenue_growth" else ""),pm[1] if pm else tail,period,filed,url,(),currency)
                if key in ("shipments","deliveries","units_sold"):
                    units=re.fullmatch(rf"({NUMBER})\s*(?:to|and|[-–])\s*({NUMBER})(?:\s+(?:vehicles|units|ships|aircraft))?",tail,re.I)
                    if units:
                        lo,hi=(float(v.replace(",","")) for v in units.groups())
                        if 0<=lo<=hi:number=dict(low=lo,high=hi,unit="units",currency=None)
                if number and pm:
                    center=number["low"];delta=float(pm[2])/100
                    number.update(low=center*(1-delta),high=center*(1+delta))
            if not revision and not number and not re.search(r"\b(?:grow|growth|increase|decrease|decline|flat|stable|above|below|between|higher|lower|improve|ramp|reach|expect|outlook|guidance|target)\w*\b|\d\s*%",sentence,re.I):continue
            rows.append({**period,"metric":key,"low":None,"high":None,"currency":currency,"unit":"text",**(number or {}),
                         "action":action,"basis":basis,"scope":target_scope,"announced":filed,"source":url,"accession":accession,"quote":sentence,
                         "context_quote":context_quote if remaining else ""})
    return rows


def _db(data):
    db=sqlite3.connect(Path(data)/"guidance_history.sqlite3",timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("""CREATE TABLE IF NOT EXISTS documents(cik TEXT, url TEXT, accession TEXT,filed TEXT,version INTEGER,
               claims TEXT,PRIMARY KEY(cik,url))""")
    db.execute("CREATE INDEX IF NOT EXISTS guidance_company_date ON documents(cik,filed)")
    return db


@lru_cache(maxsize=6000)
def _currency(path,version):
    from market_data import _csv
    units={r["currency"] for r in _csv(path) if r.get("currency")}
    return units.pop() if len(units)==1 else None


def record_document(data_dir,cik,filed,url,blocks,accession="",*,db=None,currency=None,raw=None):
    own=db is None
    db=db if db is not None else _db(data_dir)
    try:
        lower=raw.lower() if isinstance(raw,bytes) and url.lower().endswith((".htm",".html")) else b""
        structured=b"<table" in lower and any(word in lower for word in (b"financial outlook",b"business outlook",b"financial guidance",b" guidance</"))
        version=HTML_PARSER_VERSION if structured else PARSER_VERSION
        if db.execute("SELECT 1 FROM documents WHERE cik=? AND url=? AND version>=?",(str(cik),url,version)).fetchone():return
        if not currency:
            financials=Path(data_dir)/str(cik)/"fundamentals.csv"
            if financials.exists():currency=_currency(financials,financials.stat().st_mtime_ns)
        rows=passage_events(blocks,filed,url,currency,accession)
        if structured:
            rows.extend({**row,"accession":accession} for row in parse_release(raw,filed,url,report_currency=currency))
        db.execute(UPSERT_DOCUMENT,(str(cik),url,accession,filed,version,json.dumps(rows,ensure_ascii=False) if rows else ""))
        if own:db.commit()
    finally:
        if own:db.close()


UPSERT_DOCUMENT="""INSERT INTO documents VALUES(?,?,?,?,?,?) ON CONFLICT(cik,url) DO UPDATE SET
    accession=excluded.accession,filed=excluded.filed,version=excluded.version,claims=excluded.claims
    WHERE excluded.version>=documents.version"""


def refresh(cik,sub,folder,fetch):
    from market_data import _filings,_read_json,_write_json,_csv
    from insider_snapshot import window
    from requests import RequestException
    folder=Path(folder); archive=folder/"guidance.json"; old=_read_json(archive)
    start,end=window()
    filings=sub.get("filings",{})
    tables=[filings.get("recent",{})]
    failures={}
    for part in filings.get("files",[]):
        name=part.get("name","")
        if part.get("filingTo","")<start or part.get("filingFrom","")>end:continue
        if not re.fullmatch(r"CIK\d+-submissions-\d+\.json",name):continue
        try:
            cached=folder/"filings"/name
            if cached.is_file():
                table=_read_json(cached)
            else:
                table=json.loads(fetch("https://data.sec.gov/submissions/"+name))
                if not isinstance(table,dict) or not isinstance(table.get("accessionNumber"),list):
                    raise ValueError("과거 공시목록 형식 불일치")
                _write_json(cached,table)
            tables.append(table)
        except (RequestException,OSError,ValueError) as exc:failures[name]=type(exc).__name__
    candidates={}
    for table in tables:
        attrs={a:(items,desc) for a,items,desc in zip(table.get("accessionNumber",[]),table.get("items",[]),table.get("primaryDocDescription",[]))}
        for r in _filings(table,cik):
            items,description=attrs.get(r["accession"],("",""))
            if not start<=r["date"]<=end:continue
            form=r["form"].removesuffix("/A")
            if form=="8-K" and any(x in (items or "") for x in ("2.02","7.01")) or form=="6-K" and re.search("earnings|results|guidance|outlook|presentation|trading update",description or "",re.I):
                candidates[r["accession"]]=r
    prior=old.get("reviewed",{})
    names=[n.strip(" ,.") for n in [*(sub.get("tickers") or []),*(sub.get("name","").split()[:1])]]
    actual_currency=next((x["currency"] for x in reversed(_csv(folder/"fundamentals.csv")) if x.get("currency")),None)
    raw_rows=old.get("rows",[])
    for r in sorted(candidates.values(),key=lambda row:row["date"],reverse=True):
        if prior.get(r["accession"],{}).get("parser_version")==PARSER_VERSION:continue
        url=r["url"]
        try:
            raw=fetch(url)
        except (RequestException,OSError,ValueError) as exc:
            failures[url]=type(exc).__name__
            continue
        urls=[]
        for a in BeautifulSoup(raw,"html.parser").find_all("a",href=True):
            link=a["href"];label=" ".join(a.stripped_strings)
            exhibit=re.search(r"99[._-]?\d|earnings|pressrelease|presentation|outlook",link+" "+label,re.I)
            full=urljoin(url,link).split("#",1)[0]
            if exhibit and re.search(r"\.(?:html?|pdf)$",full,re.I) and full.startswith(url.rsplit("/",1)[0]+"/") and urlparse(full).hostname=="www.sec.gov":
                urls.append(full)
        urls=list(dict.fromkeys([url,*urls]))
        found=[]
        currency=actual_currency or ("USD" if r["form"].startswith("8-K") and sub.get("addresses",{}).get("business",{}).get("isForeignLocation")==0 else None)
        reviewed_sources=set()
        for source in urls:
            try:
                document=raw if source==url else fetch(source)
                if source.lower().endswith(".pdf"):
                    import fitz
                    with fitz.open(stream=document,filetype="pdf") as pdf:
                        blocks=[s.strip() for page in pdf for s in page.get_text().splitlines() if s.strip()]
                    if sum(map(len,blocks))<40:raise ValueError("PDF 원문 미확보")
                else:
                    found.extend(parse_release(document,r["date"],source,names,currency,sub.get("fiscalYearEnd") or ""))
                    from tools.collect_research_filings import _blocks
                    blocks=_blocks(document)
                found.extend(passage_events(blocks,r["date"],source,currency,r["accession"]))
                reviewed_sources.add(source)
            except (RequestException,OSError,ValueError,ImportError,RuntimeError) as exc:
                failures[source]=type(exc).__name__
        prior[r["accession"]]=dict(date=r["date"],source=url,documents=sorted(reviewed_sources),matches=len(found),
                                    parser_version=PARSER_VERSION if len(reviewed_sources)==len(urls) else 0)
        raw_rows=[x for x in raw_rows if x.get("announced")!=r["date"] or x.get("source") not in reviewed_sources]
        raw_rows.extend(dict(accession=r["accession"],**{k:v for k,v in x.items() if k!="accession"}) for x in found)
        _write_json(archive,dict(rows=raw_rows,reviewed=prior,failures=failures))
    if failures or old.get("failures"):_write_json(archive,dict(rows=raw_rows,reviewed=prior,failures=failures))
