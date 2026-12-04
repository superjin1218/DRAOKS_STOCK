"""Basic common earnings read directly from dated SEC earnings-per-share footnotes."""
from collections import defaultdict
from datetime import date
from hashlib import sha256
from pathlib import Path
import re
import threading
import zipfile


FIELDS = "metric start end filed value currency source priority".split()
NUM = re.compile(r"\(\s*[-−]?\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*\)|[-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|[—–-]")
AMOUNT = r"(?:\s|[$€£(),\d.−—–-])+"
INCOME = r"(?:(?:net\s+)?(?:income|earnings|loss|profit)(?:\s*\((?:loss|income|earnings|profit)\))?)"
COMMON = r"(?:attributable|available|allocable|allocated|applicable)\s+to\s+(?:(?:the|our)\s+)?(?:common|ordinary)\s+(?:stockholders?|shareholders?|shareowners?|shares?)"
ROW = re.compile(r"(?:numerator(?:\s+for\s+basic\s+(?:earnings|income)\s+per\s+share)?\s*:\s*(?:" + INCOME +
                 r"\s+" + COMMON + r"\s*[-—–]\s*basic\s+and\s+diluted\s*)?|" +
                 r"basic\s+(?:earnings|income|loss)\s+per\s+(?:common\s+|ordinary\s+)?share\s*:\s*|(?<![A-Za-z]))" +
                 r"(?P<label>(?:net\s+)(?:income|loss|earnings|profit)(?:\s*\((?:loss|income|earnings|profit)\))?(?:\s+" +
                 COMMON + r")?(?:\s*[-–—,]\s*(?:basic(?:\s+and\s+diluted)?))?)\s*(?P<n>" + AMOUNT +
                 r")\s*(?=denominator\b|weighted[-\s]+average|shares\s+used\s+in\s+(?:the\s+)?computation|basic\s+weighted|number\s+of\s+shares)",re.I)
CONTEXT = re.compile(r"(?:basic|diluted|net income|net loss|earnings|loss)\s*(?:and\s+diluted\s+)?(?:net income\s+)?per\s+(?:common |ordinary )?share|(?:weighted[-\s]+average|denominator).{0,40}basic",re.I)
EXCLUDE = re.compile(r"\b(?:non[-\s]?GAAP|pro\s+forma|hypothetical|predecessor|carve[- ]out|stand[- ]alone financial statements|adjusted (?:net|earnings)|class [A-Z](?:\s+common)?\s+(?:stock|shares)|earnings per (?:participating|preferred) share)\b",re.I)
SPAN = re.compile(r"\b((?:three|six|nine|twelve|3|6|9|12)\s+months?|(?:(?:two|three|four)\s+)?(?:fiscal\s+)?quarters?|(?:fiscal\s+)?years?|(?:twelve|thirteen|twenty[- ]four|twenty[- ]six|thirty[- ]six|thirty[- ]nine)\s+weeks?)\s+end(?:ed|ing)\b",re.I)
DATE = re.compile(r"(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+(\d{1,2})(?:st|nd|rd|th)?[,]?\s*(20[0123]\d)",re.I)
MONTHS = {name.lower(): n for n,name in enumerate(("January","February","March","April","May","June","July","August","September","October","November","December"),1)}
SHORT_MONTHS = {name[:3]: n for name,n in MONTHS.items()}
_LOCK = threading.RLock()
ALLOCATION_TAGS = {
    "ParticipatingSecuritiesDistributedAndUndistributedEarnings",
    "ParticipatingSecuritiesDistributedAndUndistributedEarningsLossBasic",
    "UndistributedEarningsAllocatedToParticipatingSecurities",
    "UndistributedEarningsLossAllocatedToParticipatingSecuritiesBasic",
    "UndistributedContinuingOperationEarningsLossAllocationToParticipatingSecuritiesBasic",
    "UndistributedDiscontinuedOperationEarningsLossAllocationToParticipatingSecuritiesBasic",
}
FLAG_FIELDS = "start end filed currency source concept".split()


def record_basic_computation(page,folder,filing,cik):
    """Read the basic numerator in the EPS table when an issuer uses a generic XBRL tag."""
    from lxml import etree
    from market_data import _csv,_ix_number,_write_csv
    raw=page.encode() if isinstance(page,str) else page
    lower=raw.lower()
    if b"earnings for basic computations" not in lower and b"interestonconvertibledebt" not in lower:
        return 0
    root=etree.HTML(raw)
    if root is None:
        return 0
    contexts={}
    for c in root.iter("xbrli:context"):
        identifier=next(c.iter("xbrli:identifier"),None)
        start=next(c.iter("xbrli:startdate"),None)
        end=next(c.iter("xbrli:enddate"),None)
        if (identifier is None or (identifier.text or "").lstrip("0")!=str(cik).lstrip("0") or start is None
                or end is None or next(c.iter("xbrli:segment","xbrli:scenario"),None) is not None):
            continue
        contexts[c.get("id")]=(start.text,end.text)
    units={u.get("id"):next((m.text.split(":")[-1].upper() for m in u.iter("xbrli:measure") if m.text),"")
           for u in root.iter("xbrli:unit") if next(u.iter("xbrli:divide"),None) is None}
    observations=defaultdict(set)
    for tr in root.iter("tr"):
        cells=tr.findall("td")
        label=" ".join(" ".join(cells[0].itertext()).lower().split()) if cells else ""
        explicit=re.fullmatch(r"earnings for basic computations(?:\s*\(\d+\))?",label)
        parent=re.fullmatch(r"net (?:income|loss)(?: \((?:loss|income)\))?(?: attributable to [\w .,&'-]+)?",label)
        if not explicit and not parent:
            continue
        table=next(tr.iterancestors("table"),None)
        text=" ".join(table.itertext()).casefold() if table is not None else ""
        if "weighted" not in text or re.search("non.gaap|pro forma|adjusted earnings|participating securities",text):
            continue
        if explicit and "earnings for diluted computations" not in text:
            continue
        if parent:
            # Accept the parent income only when the EPS note explicitly bridges it to diluted earnings.
            names=[{x.get("name") for x in line.iter("ix:nonfraction")} for line in table.iter("tr")]
            sequence=[s for s in names if s]
            if (len(sequence)<3 or sequence[0]!={"us-gaap:NetIncomeLoss"} or
                    {tag.rsplit(":",1)[-1] for tag in sequence[1] if tag} not in ({"InterestOnConvertibleDebtNetOfTax"},{"InterestOnConvertibleDebt"}) or
                    sequence[2]!={"us-gaap:NetIncomeLossAvailableToCommonStockholdersDiluted"} or
                    {"us-gaap:EarningsPerShareBasic"} not in sequence or {"us-gaap:WeightedAverageNumberOfSharesOutstandingBasic"} not in sequence):
                continue
        for fact in tr.iter("ix:nonfraction"):
            if parent and fact.get("name")!="us-gaap:NetIncomeLoss":
                continue
            interval=contexts.get(fact.get("contextref"))
            unit=units.get(fact.get("unitref"),"")
            value=_ix_number(fact)
            if interval and interval[1]<=filing["date"] and re.fullmatch("[A-Z]{3}",unit) and value is not None:
                observations[interval[0],interval[1],unit].add(value)
    rows=[dict(metric="cash_income",start=s,end=e,filed=filing["date"],currency=u,source=filing["url"],priority=0,value=next(iter(v)))
          for (s,e,u),v in observations.items() if len(v)==1]
    if rows:
        with _LOCK:
            path=Path(folder)/"shareholder_eps.csv"
            retained={(r["metric"],r["start"],r["end"],r["source"],r["currency"]):r for r in [*_csv(path),*rows]}
            _write_csv(path,FIELDS,retained.values())
    return len(rows)


def allocation_facts(payload,cik):
    confirmed={}
    gaap=payload.get("facts",{}).get("us-gaap",{})
    for tag in ALLOCATION_TAGS:
        for unit,values in gaap.get(tag,{}).get("units",{}).items():
            if not re.fullmatch("[A-Z]{3}",unit):continue
            for obs in values:
                if (not obs.get("start") or not obs.get("val") or obs["end"]>obs["filed"] or
                        obs.get("form","").removesuffix("/A") not in {"10-K","10-Q","20-F","40-F","6-K","8-K"}):
                    continue
                acc=obs["accn"]
                key=obs["start"],obs["end"],obs["filed"],unit
                source=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{acc}-index.htm"
                confirmed[key]=dict(start=key[0],end=key[1],filed=key[2],currency=unit,source=source,concept=tag)
    return list(confirmed.values())


def restrict_inferred(rows, flags):
    """Retain exactly the information available before disclosure of an allocation."""
    if not flags:return list(rows)
    first={}
    for f in flags:
        k=f["currency"],f["start"],f["end"]
        if k not in first or f["filed"]<first[k]:first[k]=f["filed"]
    by_currency=defaultdict(list)
    for (currency,s,e),day in first.items():by_currency[currency].append((s,e,day))
    result=[]
    for r in rows:
        if r["metric"]=="cash_income" and int(r["priority"])==5:
            stop=min((day for start,end,day in by_currency[r["currency"]]
                      if (r["start"]<=start and end<=r["end"]) or
                         (start<=r["start"] and r["end"]<=end)),default="")
            if stop and stop<=r["filed"]:continue
            if stop:r=dict(r,valid_before=stop)
        result.append(r)
    return result


def restrict_predecessor(rows,cik,data_dir):
    """A legal CIK can survive a change of accounting issuer."""
    from market_data import _csv
    path=Path(data_dir)/str(cik or "").lstrip("0")/"shareholder_successions.csv"
    if not path.is_file():return rows
    resets=_csv(path)
    result=[]
    for r in rows:
        ends=[max(x["effective"],x["announced"]) for x in resets if
              r["end"]<x["effective"] and r["filed"]<x["effective"]]
        if ends:
            if r.get("valid_before"):ends.append(r["valid_before"])
            r=dict(r,valid_before=min(ends))
        result.append(r)
    return result


def _span(days):
    if 65 <= days <= 119: return "q"
    if 150 <= days <= 205: return "h"
    if 230 <= days <= 303: return "n"
    if 364 <= days <= 371: return "y"


def _lane(words):
    words = words.lower()
    if words.startswith(("six ", "6 ", "two ", "twenty")): return "h"
    if words.startswith(("nine ", "9 ", "three fiscal", "three quarter", "thirty")): return "n"
    if "year" in words or words.startswith(("twelve month","12 month","four ")): return "y"
    return "q"


def _numbers(raw):
    text = re.sub(r"[$€£\s]", "", raw)
    values = []
    for match in NUM.finditer(raw):
        number = match.group().replace(" ", "").replace(",","").replace("−","-")
        if number in {"—","–","-"}: value=0.
        elif number.startswith("("): value=-float(number[1:-1])
        else: value=float(number)
        values.append(value)
    if not 1 <= len(values) <= 8 or text != "".join(re.sub(r"\s","",m.group()) for m in NUM.finditer(raw)):
        return []
    return values


def tables(blocks, form):
    for i,block in enumerate(blocks):
        if not isinstance(block,str) or not 55 <= len(block) <= 18000:
            continue
        lower=block.lower()
        if "share" not in lower or not any(x in lower for x in ("weighted","denominator","shares used")) or not any(x in lower for x in ("net income","net loss","net earnings","net profit")):
            continue
        if ("numerator:" not in lower and not CONTEXT.search(block)) or EXCLUDE.search(block):
            continue
        last_row=0
        for match in ROW.finditer(block):
            head = block[last_row:match.start()]
            preceding = block[:match.start()]
            last_row = match.end()
            # Restrict the source to an EPS computation. The face of a consolidated
            # income statement also has net income, EPS and share counts.
            previous = " ".join(blocks[max(0,i-2):i])
            signed = re.search(r"numerator|basic (?:income|earnings|loss) per (?:common |ordinary )?share\s*:",match.group(),re.I)
            scope = preceding+" "+previous[-500:]
            if not signed and not re.search(r"(?:comput\w+|calculat\w+|reconcil\w+).{0,120}(?:per (?:common |ordinary )?share|\bEPS\b)|(?:per (?:common |ordinary )?share|\bEPS\b).{0,75}(?:computed|calculat|reconcil)",scope,re.I):
                continue
            if EXCLUDE.search(previous[-450:]) and not signed: continue
            # Convertible debt adjustments change the diluted numerator only.
            # A later EPS-per-share amount can also reuse the full income label.
            preceding_labels = re.split(r"numerator(?:\s*[:(]|\s+for\s+basic)",head,flags=re.I)[-1]
            if re.search(r"(?:\bdiluted\s*:?\s*$|debt discount amortization|interest (?:expense|on).{0,65}convertible|"
                         r"(?:earnings|income|loss)(?:\s*\((?:loss|income)\))? per (?:common |ordinary )?share,? "
                         r"basic and diluted.{0,120}(?:from continuing operations|from discontinued operations))",
                         preceding_labels,re.I): continue
            # A subsection of per-share amounts and a two-class earnings
            # allocation can each repeat "Net income" as their final line.
            near=preceding_labels[-650:]
            if re.search(r"(?:basic|diluted)\s+(?:earnings|loss|income)(?:\s*\((?:loss|earnings|income)\))?\s+"
                         r"per (?:common |ordinary )?share\s*:.{0,230}from (?:dis)?continu(?:ed|ing) operations",near,re.I):
                continue
            common=bool(re.search(COMMON,match["label"],re.I))
            if not common and re.search(r"allocation of (?:net )?(?:earnings|income|loss) to common|unvested participating shares",near,re.I):
                continue
            values = _numbers(match["n"])
            if not values: continue
            unsigned_loss=all(v>=0 for v in values) and bool(re.fullmatch(
                r"net loss(?:\s+"+COMMON+r")?(?:\s*[-–—,]\s*basic(?: and diluted)?)?",match["label"],re.I))
            # The table itself, not a generic issuer scale, must specify its units.
            scale = re.search(r"\bin\s+(thousands|millions|billions)\b",preceding,re.I)
            if not scale: continue
            multiplier = {"thousands":1000,"millions":10**6,"billions":10**9}[scale[1].lower()]
            header = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", head)
            spans=list(SPAN.finditer(header))
            if len(spans)>1 and len({_lane(s[1]) for s in spans})==1:
                # Introductory EPS prose sometimes cites the prior year before
                # an independent, complete table header for the current year.
                header=header[spans[-1].start():]
            lanes = [_lane(words) for words in SPAN.findall(header)]
            if not lanes and form.removesuffix("/A") in {"10-K","20-F","40-F"} and re.search(r"20[0123]\d",head):
                lanes=["y"]
            if not 1<=len(lanes)<=2 or len(values)%len(lanes):continue
            dates = []
            for month,day,year in DATE.findall(header):
                n = MONTHS.get(month.lower()) or next((n for m,n in MONTHS.items() if m.startswith(month[:3].lower())),None)
                try: dates.append(date(int(year),n,int(day)).isoformat())
                except (ValueError, TypeError): pass
            yield lanes, [round(v*multiplier,6) for v in values], dates, header, match["n"], unsigned_loss, not (common or signed)


def extract(blocks, form, filed, source, contexts):
    """The original company filing supplies columns; SEC contexts supply exact dates and currency."""
    from market_data import _days
    available = defaultdict(set)
    issuer_periods = defaultdict(set)
    issuer_income = defaultdict(set)
    accession=source.rsplit("/",1)[0]+"/"
    for r in contexts:
        if not r.get("start") or r["filed"]>filed or r["end"]>filed or r["metric"] not in {"revenue","operating_income","income","cash_income","cash_income_parent"}:
            continue
        lane=_span(_days(r["start"],r["end"]))
        if not lane:continue
        bounds=r["start"],r["currency"]
        available[lane,r["end"]].add(bounds)
        if r["source"].startswith(accession) and r["filed"]==filed:
            issuer_periods[lane,r["end"]].add(bounds)
            if r["metric"] in {"income","cash_income","cash_income_parent"}:
                issuer_income[r["start"], r["end"],r["currency"]].add(float(r["value"]))
    if not available: return []
    same = {e for _,e in issuer_periods}
    if not same:return []
    # A reverse acquisition changes the accounting issuer under the same CIK.
    # Comparative periods in the successor statement may describe a different
    # company from the one investors could actually buy at that time.
    successor_basis = any(re.search(
        r"accounted for as a reverse (?:acquisition|merger)|designated (?:as )?the accounting acquirer|"
        r"pre[- ]separation financial (?:information|statements).{0,85}carve[- ]out basis",
        p, re.I) for p in blocks if isinstance(p,str))
    latest = max(same)
    observations=defaultdict(set)
    for lanes, amounts, dates, head, figures, unsigned_loss, needs_corroboration in tables(blocks, form):
        count=len(amounts)//len(lanes)
        for n,lane in enumerate(lanes):
            if len(dates)==len(amounts):
                ends=dates[n*count:(n+1)*count]
            elif len(dates)==count:
                ends=dates
            else:
                # In 20-F/6-K and annual US tables the dates and years can be on
                # separate lines. Require disclosed years and same-filing period evidence.
                years=[int(y) for y in re.findall(r"20[0123]\d",head)]
                if len(years)==len(amounts): years=years[n*count:(n+1)*count]
                if len(years)!=count:continue
                ends=[]
                for year in years:
                    anchors=re.findall(r"([A-Za-z]+)\.?\s+(\d{1,2}),",head)
                    month_days={(SHORT_MONTHS[m[:3].lower()],int(d)) for m,d in anchors if m[:3].lower() in SHORT_MONTHS}
                    possible=sorted(e for l,e in available if l==lane and e in same and int(e[:4])==year and
                                    (len(month_days)!=1 or (int(e[5:7]),int(e[8:10])) in month_days))
                    # January retailers label FY by an issuer year. Only accept exact
                    # calendar dates or an independently unambiguous same-filing year.
                    if len(possible)!=1:break
                    ends.append(possible[0])
                if len(ends)!=count:continue
            if len(set(ends)) != count or any(a<=b for a,b in zip(ends,ends[1:])):continue
            for end,val in zip(ends,amounts[n*count:(n+1)*count]):
                if successor_basis and end != latest:continue
                bounds=issuer_periods.get((lane,end),set())
                if len(bounds)!=1:continue
                start,unit=next(iter(bounds))
                if not re.fullmatch("[A-Z]{3}",unit):continue
                if unsigned_loss and val:
                    # Some issuers print losses as unsigned magnitudes. Others
                    # keep the "net loss" heading even for profitable periods.
                    signed={v for v in issuer_income[start,end,unit] if abs(v)==val}
                    if len(signed)!=1:continue
                    val=next(iter(signed))
                if "$" in figures and unit not in {"USD","AUD","CAD","HKD","NZD","TWD","SGD","MXN"}:continue
                if "€" in figures and unit!="EUR" or "£" in figures and unit!="GBP":continue
                # A 6-K or 8-K can attach financials of a proposed acquisition.
                # Verify even its monetary numerator against the issuer's own facts.
                if (needs_corroboration or form.removesuffix("/A") in {"6-K","8-K"}) and val not in issuer_income[start,end,unit]:
                    continue
                observations[start,end,unit].add(val)
    return [dict(metric="cash_income",start=s,end=e,filed=filed,value=next(iter(v)),currency=u,source=source,priority=0)
            for (s,e,u),v in sorted(observations.items()) if len(v)==1]


def dates_for(base,cik,archive=None):
    import csv
    import io
    from market_data import _csv
    folder=base/cik
    rows=_csv(folder/"facts.csv")+_csv(folder/"supplemental_facts.csv")+_csv(folder/"forecast_supplement.csv")
    if archive and f"{cik}/facts.csv" in archive.NameToInfo:
        with archive.open(f"{cik}/facts.csv") as f:
            rows.extend(r for r in csv.DictReader(io.TextIOWrapper(f,encoding="utf-8-sig"))
                        if r["metric"] in {"revenue","operating_income","income"})
    return rows


def reviewed(cik, base, blocks, filed, source, form="", fresh_contexts=()):
    from market_data import _csv, _write_csv
    base=Path(base)
    if (form.removesuffix("/A") not in {"10-Q","10-K","20-F","40-F","6-K","8-K"} or
            not str(cik).isdigit() or not source.startswith(f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/")):return
    if not any(tables(blocks,form)):return
    key=str(int(cik)); packed=base/"financials_10y.zip"
    if packed.exists():
        with zipfile.ZipFile(packed) as archive:contexts=dates_for(base,key,archive)
    else:contexts=dates_for(base,key)
    contexts.extend(fresh_contexts)
    folder=base/key
    pending=folder/"shareholder_eps_pending.csv"
    accession=source.rsplit("/",1)[0]+"/"
    if not any(r["start"] and r["source"].startswith(accession) and r["filed"]==filed
               and r["metric"] in {"income","revenue","operating_income","cash_income","cash_income_parent"} for r in contexts):
        # A filing can be reviewed before SEC publishes its Companyfacts
        # contexts. Keep only its EDGAR pointer and replay the cached original.
        with _LOCK:
            todo={r["source"]:r for r in _csv(pending)}
            if source not in todo:
                todo[source]=dict(source=source,filed=filed,form=form)
                _write_csv(pending,["source","filed","form"],todo.values())
        return
    new=extract(blocks,form,filed,source,contexts)
    dest=folder/"shareholder_eps.csv"
    with _LOCK:
        if new:
            current=_csv(dest)
            updated=[r for r in current if r["source"]!=source]+new
            _write_csv(dest,FIELDS,updated)
        if pending.is_file():
            todo=_csv(pending)
            remaining=[r for r in todo if r["source"]!=source]
            if len(remaining)!=len(todo):
                _write_csv(pending,["source","filed","form"],remaining)


def retry_after_facts(cik,folder,contexts):
    from market_data import _csv
    from tools.collect_product_passages import payload
    folder=Path(folder)
    todo=_csv(folder/"shareholder_eps_pending.csv")
    if not todo:return
    cache=folder.parent.parent/".cache"/"filing-research"/"texts"
    for r in todo:
        source=r["source"]
        serial=source.rsplit("/",2)[-2]
        if not re.fullmatch(r"\d{18}",serial):continue
        accession=serial[:10]+"-"+serial[10:12]+"-"+serial[12:]
        exhibit=sha256(source.encode()).hexdigest()[:14]
        suffixes=[f".exhibit.{exhibit}"]
        if r["form"] in {"10-K","10-Q","20-F"}:
            suffixes.append("")
        elif r["form"]=="40-F":
            import sqlite3
            db=folder.parent/"filing_research.sqlite3"
            if db.is_file():
                with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as conn:
                    primary=conn.execute("SELECT 1 FROM filings WHERE accession=? AND cik=? AND url=?",
                                         (accession,str(int(cik)),source)).fetchone()
                if primary:suffixes.append("")
        for suffix in suffixes:
            blocks=payload(cache/(accession+suffix+".json.gz"),source)
            if blocks:
                reviewed(cik,folder.parent,blocks,r["filed"],source,r["form"],contexts)
                break
