"""Recover dated GAAP observations from verified issuer income statements and EPS notes."""
import argparse
import calendar
import gzip
import hashlib
import json
import re
import sqlite3
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import FACT_FIELDS,_csv,_write_csv
from tools.collect_research_filings import _blocks

ISSUERS={"1737806":"PDD","1549802":"JD","1329099":"BIDU","1723690":"BILI"}
Q4={
    "1737806":("2026-03-25","000110465926034813","tm269789d1_ex99-1.htm"),
    "1549802":("2026-03-05","000119312526092445","d150586dex991.htm"),
    "1329099":("2026-02-26","000119312526076505","d117608dex991.htm"),
    "1723690":("2026-03-05","000119312526094863","d119863dex991.htm"),
}
PDD_NINE=("2025-11-18","000110465925113490","tm2531580d1_ex99-1.htm")
SEC="https://www.sec.gov/Archives/edgar/data/"
QUARTERS=("first","second","third","fourth")
REPORT=re.compile(r"\b(first|second|third|fourth) quarter(?: and [\w ]+?)? (20\d{2})\b",re.I)
STATEMENT=re.compile(r"(?:(?:unaudited|interim|condensed) )*consolidated statements of (income|operations)",re.I)
NUM=r"(?:\(\s*[\d,]+(?:\.\d+)?\s*\)|-?[\d,]+(?:\.\d+)?)"
VALUE_ROW=re.compile(rf"(.+?)\s+({NUM}(?:\s+{NUM})+)$")
REVS={"revenues","revenue","total net revenues"}
OP=re.compile(r"(?:\(?(?:income|profit|loss)\)?/?)+ from operations|operating (?:profit|income|loss)(?: (?:\(loss\)|\(income\)))?")
COMMON=re.compile(r"net (?:income|loss)(?:/\((?:loss|income)\))? attributable to (?:the company.s )?ordinary shareholders")
PARENT=re.compile(r"net .+ attributable to (?:baidu|(?:the )?bilibili inc..s shareholders)")


def record(metric,start,end,value,filed,source,currency="CNY",priority=0):
    return dict(metric=metric,start=start.isoformat(),end=end.isoformat(),value=int(value),filed=filed,
                currency=currency,priority=priority,source=source)


def numbers(text):
    return [Decimal(v.strip("() ").replace(",",""))*(-1 if v.startswith("(") else 1)
            for v in re.findall(NUM,text)]


def chinese(cik,lines,filed,url):
    title=" ".join(lines[:3])[:480]
    match=REPORT.search(title)
    if not match or not re.search(r"(?:announces|announced) ",title,re.I):
        return []
    q=QUARTERS.index(match[1].lower())+1
    year=int(match[2]); month=q*3
    end=date(year,month,calendar.monthrange(year,month)[1])
    start=date(year,month-2,1)
    if end.isoformat()>=filed or not url.startswith(SEC+cik+"/"):
        return []
    observations={}
    for i,line in enumerate(lines):
        if not STATEMENT.fullmatch(line.strip()):continue
        header=lines[i+1:i+8]; unit=header[0].lower()
        scale=1_000 if "in thousands" in unit else 1_000_000 if "in millions" in unit else 0
        currency_idx=next((j for j,x in enumerate(header) if x.startswith("RMB ")),None)
        if not scale or currency_idx is None:continue
        axis=" ".join(header[1:currency_idx])
        if "three months ended" not in axis.lower() or calendar.month_name[month].lower() not in axis.lower() or str(year) not in axis:continue
        currencies=re.sub(r"\(Unaudited\)","",header[currency_idx],flags=re.I).split()
        # PDD and JD use prior/current RMB, then current USD; Baidu and Bilibili
        # additionally include the immediately preceding quarter in the second column.
        col=1 if ISSUERS[cik] in {"PDD","JD"} else 2
        names=[re.sub(r"\(\d+\)","",v) for v in currencies]
        expected=["RMB","RMB","US$"] if col==1 else ["RMB","RMB","RMB"]
        if names[:3]!=expected or names[col]!="RMB":continue
        years=re.findall(r"20\d{2}",axis)
        if not years or (col==1 and years[:2]!=[str(year-1),str(year)]) or (col==2 and years[2:3]!=[str(year)]):continue
        for entry in lines[i+1+currency_idx+1:i+75]:
            if STATEMENT.fullmatch(entry) or re.search(r"^(?:NOTES TO FINANCIAL|RECONCILIATION|.+statements of cash flows|Earnings per (?:ordinary share|ADS))",entry,re.I):break
            pair=VALUE_ROW.fullmatch(entry)
            if not pair:continue
            label=re.sub(r"\(\d+\)","",pair[1]).lower()
            amounts=numbers(pair[2])
            if len(amounts)!=len(names):continue
            amount=amounts[col]*scale
            if label in REVS:metric="revenue"
            elif OP.fullmatch(label):metric="operating_income"
            elif COMMON.fullmatch(label):metric="cash_income"
            elif PARENT.fullmatch(label):metric="income"
            else:continue
            # The later 20-F reduced FY 2025 operating profit and common net income
            # by CNY 1.522bn; the release cannot establish either revised quarter.
            if cik=="1737806" and end==date(2025,12,31) and metric in {"cash_income","operating_income"}:continue
            periods=[(start,amount)]
            # In PDD's report the two RMB current columns explicitly identify
            # both the stand-alone quarter and cumulative YTD on the same GAAP basis.
            if (cik=="1737806" and q in (2,3) and names==["RMB","RMB","US$"]*2
                    and ("six months" if q==2 else "nine months") in axis.lower()
                    and years==[str(year-1),str(year)]*2):
                periods.append((date(year,1,1),amounts[4]*scale))
            for beginning,value in periods:
                row=record(metric,beginning,end,value,filed,url,priority=1 if metric=="income" else 0)
                key=(metric,beginning)
                if key in observations and observations[key]["value"]!=row["value"]:
                    raise ValueError(f"Conflicting {metric} in {url}")
                observations[key]=row
    return list(observations.values())


def documents(cik,cache,db):
    for filed,acc in db.execute("SELECT filed,accession FROM filings WHERE cik=? AND form='6-K' ORDER BY filed",(cik,)):
        manifest=cache/(acc+".exhibits.json.gz")
        if not manifest.exists():continue
        for exhibit in json.loads(gzip.decompress(manifest.read_bytes())):
            url=exhibit["url"]
            doc=cache/(acc+".exhibit."+hashlib.sha256(url.encode()).hexdigest()[:14]+".json.gz")
            if doc.exists():yield filed,url,json.loads(gzip.decompress(doc.read_bytes()))
    if cik not in Q4:return
    for filed,acc,filename in [Q4[cik]]+([PDD_NINE] if cik=="1737806" else []):
        old=cache.parents[1]/"per-interims"/filename
        if old.exists():yield filed,SEC+cik+"/"+acc+"/"+filename,_blocks(old.read_bytes())


def argenx(lines,filed,url):
    header="UNAUDITED CONDENSED CONSOLIDATED INTERIM STATEMENTS OF PROFIT OR LOSS"
    if header not in lines or not url.startswith(SEC+"1697862/"):
        return []
    p=lines.index(header)
    for i in range(p+1,min(len(lines)-4,p+8)):
        if not lines[i].startswith("Three Months Ended"):continue
        month=next((m for m in (3,6,9,12) if calendar.month_name[m] in lines[i+1]),None)
        unit=re.fullmatch(r"\(in millions of \$ except (?:for )?per share data\)((?:20\d\d){2,4})",lines[i+2])
        if not month or not unit:continue
        years=re.findall("20[0-9]{2}",unit[1])
        if years[:2]!=[str(int(years[0])),str(int(years[0])-1)]:continue
        year=int(years[0]); end=date(year,month,calendar.monthrange(year,month)[1])
        if end.isoformat()>=filed:continue
        rows=[]
        for text in lines[i+3:i+32]:
            for label,metric in (("Operating profit$","operating_income"),("Owners of the parent$","income")):
                if not text.startswith(label):continue
                amounts=numbers(text[len(label):])
                if len(amounts)==len(years):
                    rows.append(record(metric,date(year,month-2,1),end,amounts[0]*1_000_000,filed,url,
                                       "USD",1 if metric=="income" else 0))
        return rows
    return []


def fvcb(cache,db):
    result=[]
    for filed,acc,url,end in db.execute("SELECT filed,accession,url,period FROM filings WHERE cik='1675644' AND form='10-Q'"):
        path=cache/(acc+".json.gz")
        if not path.exists():continue
        t=json.loads(gzip.decompress(path.read_bytes()))
        if not any("dividing net income available to common shareholders" in x.lower() for x in t):continue
        if not any("($ in thousands, except per share data)" in x for x in t):continue
        day=date.fromisoformat(end);y=day.year
        for i,entry in enumerate(t):
            if not entry.startswith("Net income$") or not t[i+1].startswith("Weighted average - basic shares"):continue
            axis=t[i-2].lower()
            spans=[3]+([day.month] if day.month!=3 else [])
            years="".join(str(n) for _ in spans for n in (y,y-1))
            if t[i-1]!=years or not axis.startswith("three months ended ") or calendar.month_name[day.month].lower() not in axis:continue
            if len(spans)==2 and ("six months ended" if day.month==6 else "nine months ended") not in axis:continue
            nums=numbers(entry.removeprefix("Net income"))
            if len(nums)!=len(years)//4:continue
            for j,span in enumerate(spans):
                for k,year in enumerate((y,y-1)):
                    stop=date(year,day.month,day.day);start=date(year,day.month-span+1,1)
                    result.append(record("cash_income",start,stop,nums[j*2+k]*1000,filed,url,"USD"))
    return result


def main(data,cache):
    data=Path(data);cache=Path(cache)
    with sqlite3.connect((data/"filing_research.sqlite3").resolve().as_uri()+"?mode=ro",uri=True) as db:
        for cik in (*ISSUERS,"1675644","1697862"):
            if cik=="1675644":
                rows=fvcb(cache,db)
            elif cik=="1697862":
                rows=[r for day,url,text in documents(cik,cache,db) for r in argenx(text,day,url)]
            else:
                rows=[r for day,url,text in documents(cik,cache,db) for r in chinese(cik,text,day,url)]
            if not rows:continue
            dest=data/cik/"supplemental_facts.csv"
            new={(r["source"],r["metric"],r["start"],r["end"]):r for r in rows}
            existing=[r for r in _csv(dest) if (r["source"],r["metric"],r["start"],r["end"]) not in new]
            if cik=="1737806":
                _,accession,doc=Q4[cik]
                superseded=SEC+cik+"/"+accession+"/"+doc
                existing=[r for r in existing if not (r["source"]==superseded and r["end"]=="2025-12-31"
                          and r["metric"] in {"cash_income","operating_income"})]
            _write_csv(dest,FACT_FIELDS,[*existing,*new.values()])
            print(ISSUERS.get(cik,"FVCB" if cik=="1675644" else "ARGX"),len(new),sorted({r["end"] for r in rows}),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data",type=Path,default=ROOT/"data")
    p.add_argument("--cache",type=Path,default=ROOT/".cache"/"filing-research"/"texts")
    args=p.parse_args();main(args.data,args.cache)
