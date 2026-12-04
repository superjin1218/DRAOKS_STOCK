"""Retrieve named comparison companies' annual results and no-CIK banks' FDIC Call Reports."""
import csv
import json
import sys
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import _write_csv
from tools.collect_research_filings import get

DATA=ROOT/"data"
FDIC={
    "ASBH":("American Savings Bank, National Association","HI"),
    "OZK":("Bank OZK","AR"),"PFBC":("Preferred Bank","CA"),
    "FRBA":("First Bank","NJ"),"HIFS":("Hingham Institution for Savings","MA"),
    "NBN":("Northeast Bank","ME"),"RCBC":("River City Bank","CA"),
    "SSBI":("Summit State Bank","CA"),"TOWN":("TowneBank","VA"),
}


def bank_rows():
    out=[]
    for ticker,(name,state) in FDIC.items():
        url="https://api.fdic.gov/banks/institutions?"+urlencode(dict(filters=f'ACTIVE:1 AND STALP:{state} AND NAME:"{name}"',
             fields="CERT,NAME,STALP,CITY,WEBADDR,REGAGNT,BKCLASS",format="json"))
        try:
            rows=[r["data"] for r in json.loads(get(url)).get("data",[])]
            matches=[r for r in rows if r["NAME"].casefold()==name.casefold() and r["STALP"]==state]
            if len(matches)!=1:
                print(ticker,"FDIC identity unresolved",flush=True)
                continue
            r=matches[0]
            cert=r["CERT"]
            orig="https://api.fdic.gov/banks/financials?"+urlencode(dict(filters=f"CERT:{cert}",sort_by="REPDTE",sort_order="DESC",
                   fields="CERT,REPDTE,NAME,ASSET,DEP,EQ,NETINC,NETINTINC",limit=1,format="json"))
            f=json.loads(get(orig))["data"][0]["data"]
            if int(f["CERT"])!=int(cert):
                continue
            period=str(f["REPDTE"])[:10]
            dated_url="https://api.fdic.gov/banks/financials?"+urlencode(dict(filters=f"CERT:{cert} AND REPDTE:{period.replace('-','')}",
                      fields="CERT,REPDTE,NAME,ASSET,DEP,EQ,NETINC,NETINTINC",limit=1,format="json"))
            if len(period)==8:
                period=period[:4]+"-"+period[4:6]+"-"+period[6:]
            out.append(dict(ticker=ticker,name=name,cert=cert,state=state,city=r.get("CITY",""),period=period,
                       assets_usd_thousands=f.get("ASSET"),deposits_usd_thousands=f.get("DEP"),equity_usd_thousands=f.get("EQ"),
                       net_income_ytd_usd_thousands=f.get("NETINC"),source=dated_url,
                       identity_source=f"https://banks.data.fdic.gov/bankfind-suite/bankfind/details/{cert}",website=r.get("WEBADDR","")))
        except Exception as exc:
            print(ticker,str(exc)[:160],flush=True)
    if out:
        save("fdic_bank_review.csv",out)


def save(name,rows):
    path=DATA/name
    existing={}
    if path.exists():
        with path.open(encoding="utf-8-sig",newline="") as source:
            existing={r["ticker"]:r for r in csv.DictReader(source)}
    for r in rows:
        existing[r["ticker"]]=r
    _write_csv(path,list(rows[0]),existing.values())


def annual(ticker,cik,payload):
    concepts=payload.get("facts",{})
    by={}
    aliases={"revenue":("Revenues","Revenue","SalesRevenueNet","RevenueFromContractWithCustomerExcludingAssessedTax"),
             "op":("OperatingIncomeLoss","ProfitLossFromOperatingActivities")}
    for key,tags in aliases.items():
        for tag in reversed(tags):
            concept=next((v[tag] for v in concepts.values() if tag in v),{})
            for unit,rs in concept.get("units",{}).items():
                for r in rs:
                    if len(unit)!=3 or not r.get("start") or r.get("form") not in {"10-K","20-F","40-F"}:
                        continue
                    if not 345 <= (date.fromisoformat(r["end"])-date.fromisoformat(r["start"])).days <=375:
                        continue
                    by.setdefault((r["end"],r["filed"],r["accn"],unit),{})[key]=r["val"]
    options=[(k,a) for k,a in by.items() if a.get("revenue",0)>0]
    if not options:
        return
    (end,filed,acc,unit),latest=max(options)
    if (date.today()-date.fromisoformat(end)).days>800:
        return
    # Bank fee income can be tagged as contract revenue. A bank's total income
    # includes net interest income, so those operating margin/growth ratios do
    # not compare with nonfinancial issuers.
    tags=set().union(*(set(group) for group in concepts.values()))
    if {"InterestAndFeeIncomeLoansAndLeases","InterestIncomeExpenseNet"}.intersection(tags):
        return
    prev=max(((k,a) for k,a in options if k[3]==unit and k[1]<=filed and
            345<=(date.fromisoformat(end)-date.fromisoformat(k[0])).days<=378),default=(None,None))[1]
    return dict(ticker=ticker,period=end,filed=filed,currency=unit,
        annual_operating_margin=(100*latest["op"]/latest["revenue"]) if "op" in latest else None,
        annual_revenue_growth=(100*(latest["revenue"]/prev["revenue"]-1)) if prev else None,
        source=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{acc}-index.htm")


def run():
    bank_rows()
    listing=json.loads(get("https://www.sec.gov/files/company_tickers_exchange.json"))
    roster={r["ticker"]:str(r["cik"]) for r in (dict(zip(listing["fields"],r)) for r in listing["data"])}
    cases=json.loads((DATA/"peer_cases.json").read_text(encoding="utf-8"))
    wanted=set(cases)|{r[0] for c in cases.values() for r in c["rows"]}|{"REX"}
    rows=[]
    for ticker in sorted(wanted):
        if ticker not in roster:
            continue
        cik=roster[ticker]
        try:
            rec=annual(ticker,cik,json.loads(get("https://data.sec.gov/api/xbrl/companyfacts/CIK"+cik.zfill(10)+".json")))
            if rec:
                rows.append(rec)
                print(ticker,rec["period"],flush=True)
        except Exception as exc:
            print(ticker,str(exc)[:150],flush=True)
    if rows:
        save("peer_financials.csv",rows)


if __name__=="__main__":
    run()
