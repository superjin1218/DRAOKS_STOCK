"""Pre-combination issuers with a separately evidenced redeemable public common class."""
import re
import gzip
import json
from datetime import date,datetime
from math import log

from filing_research import open_store

REDEEM=re.compile(r"\b(?:common stock|common shares?|ordinary shares?)\b.{0,65}?\bsubject to (?:possible |potential )?redemption\b",re.I)
METRICS={"redeemable_common_musd":("환매 대상 보통주 장부액","USD million"),
         "redemption_per_share":("공시 주당 환매가","USD/share")}
TERMINAL={"combination_completed","liquidation","shell_status_changed"}


def label_price(label,period):
    dates=re.findall(r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+\d{1,2},\s*20\d{2}\b",label,re.I)
    if not dates:
        return None
    for fmt in ("%B %d, %Y","%b %d, %Y"):
        try:
            first=datetime.strptime(" ".join(dates[0].replace(".","").split()),fmt).date().isoformat()
            break
        except ValueError:
            first=None
    if first!=period:
        return None
    search=label[REDEEM.search(label).end():] if REDEEM.search(label) else ""
    match=re.search(r"\b(?:redemption (?:value|price)(?:s)?(?: of)?|shares? at(?: approximately)?)\s*(?:approximately |of )?\$\s*([\d,]+\.\d{1,4})\b(?:(?!par value|balance).){0,45}?per (?:common |ordinary )?share",search,re.I)
    if match:
        return float(match[1].replace(",",""))


def termination_dates(data):
    """First public notice of a confirmed closing, liquidation or loss of shell status."""
    from industry_analysis import csv_rows
    dates={}
    for r in [*csv_rows(data/"shell_exits.csv"),*csv_rows(data/"shell_review.csv")]:
        if r.get("status") not in TERMINAL:
            continue
        cik=r.get("cik","")
        filed=r.get("event_date","")
        if not (cik.isdecimal() and re.fullmatch(r"\d{4}-\d{2}-\d{2}",filed)
                and r.get("event_source","").startswith("https://www.sec.gov/Archives/edgar/data/"+str(int(cik))+"/")):
            continue
        dates[cik]=min(dates.get(cik,filed),filed)
    return dates


def periods(data,as_of=None,*,apply_terminations=True):
    from industry_analysis import csv_rows
    as_of=as_of or date.today()
    if isinstance(as_of,str):
        as_of=date.fromisoformat(as_of)
    cutoff=as_of.isoformat()
    ended=termination_dates(data) if apply_terminations else {}
    rows=list(csv_rows(data/"spac_redemptions.csv"))
    if not (data/"filing_research.sqlite3").is_file():
        return {}
    common={r["cik"] for r in csv_rows(data/"universe.csv") if r.get("kind","보통주")=="보통주"}
    with open_store(data) as db:
        registered={r[0] for r in db.execute("SELECT cik FROM issuers WHERE sic='6770'")}
        completed={cik:day for cik,day in db.execute("""SELECT cik,MAX(filed) FROM filings WHERE active=1
             AND form LIKE '8-K%' AND items LIKE '%2.01%' AND filed<=? GROUP BY cik""",(cutoff,))}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='spac_rows'").fetchone():
            rows.extend(dict(r) for r in db.execute("""SELECT i.cik,i.ticker,i.name,f.filed,f.period,f.url AS source,
                  s.redeemable_common_musd,s.redemption_per_share,s.quote,s.basis FROM spac_rows s JOIN filings f USING(accession)
                  JOIN issuers i ON i.cik=f.cik WHERE f.active=1"""))
    grouped={}
    for r in rows:
        if (r["cik"] not in common or r["cik"] not in registered or completed.get(r["cik"],"")>=r["filed"]
               or ended.get(r["cik"],"9999")<=cutoff or r["filed"]>cutoff
               or not 0<= (as_of-date.fromisoformat(r["period"])).days<=265):
            continue
        cohort=grouped.setdefault(r["period"],{})
        previous=cohort.get(r["ticker"])
        if not previous or r["filed"]>=previous["filed"]:
            cohort[r["ticker"]]=r
    return grouped


def eligible(data,as_of=None,*,apply_terminations=True):
    return latest_by_ticker(periods(data,as_of,apply_terminations=apply_terminations))


def latest_by_ticker(grouped):
    return {t:r for period in sorted(grouped) for t,r in grouped[period].items()}


def comparison(symbol,history):
    periods_available=[p for p in sorted(history,reverse=True) if symbol in history[p]]
    for period in periods_available:
        cohort=history[period]
        peers=candidates(symbol,cohort)
        if len(peers)>=3:
            return cohort[symbol],peers
    if periods_available:
        cohort=history[periods_available[0]]
        return cohort[symbol],candidates(symbol,cohort)
    return None,[]


def candidates(symbol,by_symbol):
    own=by_symbol.get(symbol)
    if not own:
        return []
    ranked=[]
    for r in by_symbol.values():
        if r["cik"]==own["cik"] or r["period"]!=own["period"]:
            continue
        factor=float(r["redeemable_common_musd"])/float(own["redeemable_common_musd"])
        if not .33<=factor<=3:
            continue
        ranked.append((abs(log(factor)),r["ticker"],r))
    return [r for _,__,r in sorted(ranked)[:5]]


def attach(target,r):
    for k,(label,unit) in METRICS.items():
        if r.get(k):
            target["metrics"][k]=float(r[k])
            target["metric_dates"][k]=r["period"]
            target["metric_sources"][k]=r["source"]
            target.setdefault("metric_units",{})[k]=unit
            target.setdefault("metric_notes",{})[k]=label+" · "+r["basis"]
    return target


def quoted(target,r,data,symbol,day):
    from market_data import load_prices
    if not day or not r.get("redemption_per_share") or r["filed"]>=day or not (data/"prices"/(symbol+".csv")).is_file():
        return
    prices=load_prices(symbol,data)
    if (prices.get("split_data_from") or "9999")>r["period"] or any(d>r["period"] for d in prices.get("splits",{})):
        return
    price=next((p["close"] for p in prices.get("history",()) if p["date"]==day),None)
    if not price or price<=0:
        return
    k="spac_price_to_redemption"
    target["metrics"][k]=float(price)/float(r["redemption_per_share"])
    target["metric_dates"][k]=day
    target["metric_sources"][k]=r["source"]
    target.setdefault("metric_fundamentals_dates",{})[k]=r["period"]
    target.setdefault("metric_units",{})[k]="배"
    target.setdefault("metric_notes",{})[k]="같은 거래일의 Yahoo 보통주 종가 / 거래일 전에 공개한 SEC 주당 환매가"


def statement_row(blocks,period):
    for text in blocks:
        if not 38<=len(text)<=850 or not REDEEM.match(re.sub(r"^(?:Class [A-Z]+\s+)?","",text,flags=re.I)):
            continue
        if re.search(r"preferred|cash flow|earnings per share",text,re.I):
            continue
        # Require an actual face amount at the end of the row. Reconcile the
        # first column with the independently printed share count and price.
        count=re.search(r"(\d{1,3}(?:,\d{3})+)(?: and (?:\d[\d,]*|no|zero))? shares? (?:issued and outstanding )?at (?:a )?redemption value",text,re.I)
        price=re.search(r"(?:at (?:a )?redemption value of|at a redemption price of) (?:approximately )?\$\s*(\d+\.\d+)\b",text,re.I)
        amounts=re.search(r"(?:^|\s)(?:\$\s*)?(\d{1,3}(?:,\d{3})+)(?:\s+(?:\$\s*)?(\d{1,3}(?:,\d{3})+|[-—–]))?\s*$",text)
        if not (count and price and amounts):
            continue
        value=float(price[1])
        shares=int(count[1].replace(",",""))
        book=int(amounts[1].replace(",",""))
        if value<=0 or shares<=0 or book<=0 or abs(book/shares-value)>max(.015,value*.002):
            continue
        dates=re.findall(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s*20\d{2}\b",text,re.I)
        if dates and datetime.strptime(dates[0],"%B %d, %Y").date().isoformat()!=period:
            continue
        if amounts[2] and not dates:
            continue
        return book/1e6,value,text,"SEC 기말 재무상태표의 환매 보통주 수 × 공시 주당 환매가를 같은 행의 장부액과 대조"


def update_recent(data):
    with open_store(data) as db:
        db.execute("CREATE TABLE IF NOT EXISTS spac_scan(accession TEXT PRIMARY KEY,version INTEGER)")
        db.execute("""CREATE TABLE IF NOT EXISTS spac_rows(accession TEXT PRIMARY KEY,redeemable_common_musd REAL,
                    redemption_per_share REAL,quote TEXT,basis TEXT)""")
        pending=list(db.execute("""SELECT f.accession,f.period FROM filings f JOIN issuers i USING(cik)
                  LEFT JOIN spac_scan s USING(accession) WHERE f.active=1 AND i.sic='6770' AND f.priority IN (0,1)
                  AND f.status='reviewed' AND s.version IS NULL"""))
    records=[]
    scanned=[]
    for acc,period in pending:
        path=data.parent/".cache"/"filing-research"/"texts"/(acc+".json.gz")
        if path.is_file():
            sample=statement_row(json.loads(gzip.decompress(path.read_bytes())),period)
            if sample:
                records.append((acc,*sample))
            scanned.append((acc,1))
    with open_store(data) as db:
        db.executemany("INSERT OR REPLACE INTO spac_rows VALUES (?,?,?,?,?)",records)
        db.executemany("INSERT OR REPLACE INTO spac_scan VALUES (?,?)",scanned)
