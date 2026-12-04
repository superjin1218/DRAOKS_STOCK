"""Publish per-security coverage with separate denominators for each exchange."""
import argparse
import csv
import json
import sqlite3
import sys
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from diligence_financials import LABELS,reconcile_per
from filing_window import bounds
from market_data import _csv,_read_json,_write_json,_write_csv

TOPICS={"classification":"세부 사업","competition":"경쟁사·경쟁 공시","share":"시장점유율 원문",
        "guidance":"회사 가이던스","revenue_guidance":"매출액 가이던스","insiders":"내부자 매수",
        "dilution":"희석 관련 공시","expansion":"증설 관련 공시","customers":"고객 관련 공시"}


def query(path,sql,args=()):
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=30)) as db:
            yield from db.execute(sql,args)


def build(data,graph):
    from guidance import PARSER_VERSION,events_in_window
    from industry_analysis import issuer_reviews,directory
    start,end=bounds()
    roster=_csv(data/"universe.csv")
    classification=issuer_reviews(graph,data) if graph.exists() else {}
    if graph.exists():
        terms=directory(graph,data)["industries"]
        _write_json(data/"industry_search.json",[{k:r.get(k,"") for k in (
            "code","name_ko","name_en","path","level","examples","member_count","verified_count")} for r in terms])
    evidence=defaultdict(set)
    filing_db=data/"filing_window.sqlite3"
    for cik,topic in query(filing_db,"SELECT DISTINCT e.issuer,e.topic FROM excerpts e JOIN filings f USING(issuer,accession) WHERE f.filed BETWEEN ? AND ?",(start,end)):
        evidence[cik].add(topic)
    for cik, in query(data/"filing_research.sqlite3","SELECT DISTINCT cik FROM screened_peers"):
        evidence[cik].add("competition")
    for cik, in query(graph,"SELECT DISTINCT issuer FROM rg_peer WHERE url!='' AND asof BETWEEN ? AND ?",(start,end)):
        evidence[cik].add("competition")
    def guides(cik,rows):
        for r in events_in_window(rows,start,end):
            if start<=r.get("announced","")<=end and r.get("source"):
                evidence[cik].add("guidance")
                if (r.get("metric")=="revenue" and r.get("scope","company")=="company" and r.get("unit")=="currency"
                        and r.get("currency") and any(isinstance(r.get(k),(float,int)) for k in ("low","target"))):
                    evidence[cik].add("revenue_guidance")
    for cik,encoded in query(data/"guidance_history.sqlite3","SELECT cik,claims FROM documents WHERE filed BETWEEN ? AND ? AND version>=? AND claims NOT IN ('','[]')",(start,end,PARSER_VERSION)):
        guides(cik,json.loads(encoded))
    manual=_read_json(data/"guidance_verified.json")
    for r in roster:
        cik=r["cik"] or r["ticker"]
        guides(cik,manual.get(r["ticker"],[]))
    for folder in data.glob("*/guidance.json"):
        guides(folder.parent.name,_read_json(folder).get("rows",[]))
    for cik, in query(data/"insider_activity.sqlite3","SELECT DISTINCT t.cik FROM trades t JOIN forms f USING(accession) WHERE t.code='P' AND t.review_state='확인' AND f.filed BETWEEN ? AND ? AND t.date<=?",(start,end,end)):
        evidence[cik].add("insiders")
    from sector_watch import _share, _references
    for cik,url,filed,period,signals in query(data/"sector_evidence.sqlite3","SELECT cik,url,filed,period,signals FROM documents WHERE filed BETWEEN ? AND ? AND signals LIKE '%\"share\"%'",(start,end)):
        for r in json.loads(signals):
            if r["kind"]=="share" and _share(dict(r,source=url,filed=filed,filing_period=period)):
                evidence[cik].add("share")
                break
    from datetime import date
    for file in data.glob("*/research-supplement.json"):
        shares,_=_references(data,file.parent.name,date.fromisoformat(end))
        if shares:evidence[file.parent.name].add("share")
    deposit_file=data/"fdic_deposit_shares.csv"
    if deposit_file.is_file():
        with deposit_file.open(encoding="utf-8-sig",newline="") as source:
            for r in csv.DictReader(source):
                if start<=r["period"]<=end and r["filed"]<=end and 0<=int(r["numerator"])<=int(r["denominator"]) and int(r["denominator"])>0:
                    evidence[r["cik"] or r["ticker"]].add("share")
    windows={c:(status,note) for c,status,note in query(filing_db,"SELECT issuer,status,note FROM issuers")}
    counts={c:(n,b,m) for c,n,b,m in query(filing_db,"SELECT issuer,COUNT(*),SUM(body),SUM(body AND manifest AND exhibits=extracted) FROM filings WHERE filed BETWEEN ? AND ? GROUP BY issuer",(start,end))}
    fin_path=data/"listing_financial_review.sqlite3"
    day=next((r[0] for r in query(fin_path,"SELECT MAX(day) FROM reviews")),"")
    fin={}
    points={}
    checked=Counter()
    closes=Counter()
    caps=Counter()
    identities={(r["ticker"],r["cik"]) for r in roster}
    for ticker,cik,payload in query(fin_path,"SELECT ticker,cik,payload FROM reviews WHERE day=?",(day,)):
        parsed=json.loads(payload)
        reconcile_per(parsed)
        if (ticker,cik) in identities:
            fin[ticker,cik]={k:v["status"] for k,v in parsed["metrics"].items()}
            values={}
            for key in LABELS:
                point=parsed["metrics"].get(key,{})
                for name in ("value","unit","start","period","filed","source","reason"):
                    values[key+"_"+name]=point.get(name)
            audit=parsed.get("audit",{})
            values["per_source_check"]=audit.get("분모_대조")
            for column,field in (("close_check","종가_대조"),("market_cap_check","SEC표지_시총대조"),
                                 ("per_reference_income","SEC_독립대조액"),("per_rounding_tolerance","EPS_반올림_허용액"),
                                 ("per_reference_sources","SEC_대조원문")):
                values[column]=audit.get(field)
            points[ticker,cik]=values
            result=audit.get("분모_대조")
            if result:checked[result]+=1
            closes[audit.get("종가_대조") or "기준일 시세 없음"]+=1
            caps[audit.get("SEC표지_시총대조") or "기준일 시세 없음"]+=1
    for ticker,cik,payload in query(data/"latest_listing_financials.sqlite3","SELECT ticker,cik,payload FROM reviews"):
        if (ticker,cik) not in identities:
            continue
        parsed=json.loads(payload)
        reconcile_per(parsed)
        values=points.setdefault((ticker,cik),{})
        values["latest_close"]=parsed["metrics"]["per"].get("price_date")
        values["latest_disclosure_cutoff"]=parsed.get("filing_cutoff")
        for key in ("per","pbr","psr"):
            point=parsed["metrics"][key]
            for name in ("status","value","start","period","filed","observed","source","reason","denominator","currency","market_cap","shares_value","shares_date","shares_source","estimated"):
                values["latest_"+key+"_"+name]=point.get(name)
    totals=defaultdict(Counter)
    rows=[]
    for r in roster:
        ticker,cik=r["ticker"],r["cik"] or r["ticker"]
        n,b,m=counts.get(cik,(0,0,0))
        state=windows.get(cik,("pending",""))[0]
        row=dict(r,asof=day,inventory=state,filings_listed=n,bodies=b,complete_filings=m)
        review=classification.get(cik,{})
        row["classification"]=review.get("label") or "검토 대기"
        for field in TOPICS:
            if field!="classification":
                row[field]="공시 근거 있음" if field in evidence[cik] else "추가 검토"
        for key in LABELS:
            row[key]=fin.get((ticker,r["cik"]),{}).get(key,"검토 대기")
        row.update(points.get((ticker,r["cik"]),{}))
        rows.append(row)
        for venue in ("전체",r["exchange"]):
            totals[venue]["종목"]+=1
            for field in (*LABELS,*TOPICS):
                totals[venue][field+"|"+row[field]]+=1
    datafile=data/"diligence_register.csv"
    fields=list(dict.fromkeys(k for r in rows for k in r))
    # Preserve negative numeric measurements while escaping formula-like external company names.
    for row in rows:
        for col in ("ticker","name","cik","kind","exchange"):
            if str(row.get(col,"")).lstrip().startswith(("=","+","-","@")):
                row[col]="'"+row[col]
    _write_csv(datafile,fields,rows)
    from filing_window import window_totals
    _write_json(data/"diligence_register.json",dict(start=start,end=end,asof=day,generated=datetime.now(timezone.utc).isoformat(),
        labels={**LABELS,**TOPICS},totals=totals,filing_window=window_totals(data),per_audit=checked,close_audit=closes,market_cap_audit=caps,
        issuers=len({r["cik"] or r["ticker"] for r in roster})))
    print(f"{len(rows)}개 종목 · 재무 {len(fin)}개 증권 · {start} ~ {end}",flush=True)
    if graph.is_file() and graph.name=="folio.sqlite3":
        from app import create_app
        snapshot=create_app(data,graph.parent,workers=False).state.coverage_snapshot(0)
        _write_json(data/"research_coverage_snapshot.json",snapshot)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--data",type=Path,default=ROOT/"data")
    p.add_argument("--graph",type=Path)
    a=p.parse_args()
    build(a.data,a.graph or a.data.parent/".local"/"folio.sqlite3")
