"""Checkpoint a same-session review of every listing using the dashboard's own inputs."""
import argparse
import atexit
import json
import sqlite3
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from diligence_financials import listing, verify_inputs, share_change, reconcile_per
from market_data import _csv, last_valuation_day, load_prices, _valuation_roster

VERSION=2
_archive=None


def setup(data):
    from financial_snapshot import enable_archive_reuse
    enable_archive_reuse()
    global _archive
    path=data.parent/".cache"/"us-equities"/"companyfacts.zip"
    if path.is_file():
        _archive=zipfile.ZipFile(path)
        atexit.register(_archive.close)


def calculate(args):
    data,r,day,filing_cutoff=args
    result=listing(data,r,day,_archive,filing_cutoff=filing_cutoff)
    audit_row(data,result)
    return result


def audit_row(data,row):
    from tools.audit_valuations import raw_companyfacts
    ticker,cik,day=row["ticker"],row["cik"],row["asof"]
    path=data/"universe.csv"
    roster,class_counts=_valuation_roster(path,path.stat().st_mtime_ns)
    item=roster.get(ticker,{})
    payload=raw_companyfacts(data.parent/".cache"/"per-audit",cik) if cik else {}
    single=bool(cik and item.get("cik")==cik and class_counts[cik]==1 and item["kind"]!="ADR")
    row["metrics"]["share_change"]=share_change(payload,day,single)
    per=row["metrics"]["per"]
    quote=dict(price_date=day,quarter_close=per.get("price"),per=per["value"],per_start=per.get("start"),
               per_fundamentals_date=per.get("period"),per_fundamentals_filed=per.get("filed"),
               currency=per["currency"],fx_rate=per.get("fx"),market_cap=per.get("market_cap"),
               per_denominator=per.get("denominator"),shares_date=per.get("shares_date",""))
    row["audit"]=verify_inputs(data,ticker,cik,quote,day,payload,filing_cutoff=row.get("filing_cutoff")) if per.get("price_date") else {}
    reconcile_per(row)


def audit_current(data,db,day,tickers=()):
    todo=list(db.execute("SELECT ticker,cik FROM reviews WHERE day=? AND json_type(payload,'$.metrics.share_change') IS NULL",(day,)))
    if tickers:
        todo=[row for row in todo if row[0] in tickers]
    updates=[]
    for n,(symbol,issuer) in enumerate(todo,1):
        packed=db.execute("SELECT payload FROM reviews WHERE ticker=? AND cik=? AND day=?",(symbol,issuer,day)).fetchone()
        row=json.loads(packed[0])
        audit_row(data,row)
        updates.append((json.dumps(row,ensure_ascii=False,allow_nan=False),symbol,issuer,day,packed[0]))
        if len(updates)>=25 or n==len(todo):
            with db:
                db.executemany("UPDATE reviews SET payload=? WHERE ticker=? AND cik=? AND day=? AND payload=?",updates)
            updates.clear()
        if n%500==0:print(f"원표 대조 {n}/{len(todo)}",flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--asof")
    parser.add_argument("--workers",type=int,default=2)
    parser.add_argument("--force",action="store_true")
    parser.add_argument("--audit-only",action="store_true")
    parser.add_argument("--ticker",action="append")
    parser.add_argument("--latest",action="store_true")
    args=parser.parse_args()
    data=args.data.resolve()
    day=args.asof or max(last_valuation_day(load_prices(s,data)) for s in ("AAPL","MSFT"))
    if not day:
        parser.error("비교 기준 거래일을 확인할 수 없습니다. --asof YYYY-MM-DD를 지정하세요.")
    roster=_csv(data/"universe.csv")
    priority=("AXTI","CCL","QURE","AAPL","MSFT","JPM","O","TSM","GOOG","GOOGL")
    roster.sort(key=lambda r:priority.index(r["ticker"]) if r["ticker"] in priority else len(priority))
    filename="latest_listing_financials.sqlite3" if args.latest else "listing_financial_review.sqlite3"
    cutoff=datetime.now(ZoneInfo("America/New_York")).date().isoformat() if args.latest else None
    with sqlite3.connect(data/filename,timeout=45) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE IF NOT EXISTS reviews(ticker TEXT,cik TEXT,day TEXT,version INTEGER,payload TEXT,PRIMARY KEY(ticker,cik,day))")
        if args.audit_only:
            audit_current(data,db,day,args.ticker)
            return
        done=set() if args.force else set(db.execute("SELECT ticker,cik FROM reviews WHERE day=? AND version=?",(day,VERSION)))
        rows=[r for r in roster if (not args.ticker or r["ticker"] in args.ticker) and (r["ticker"],r["cik"]) not in done]
        print(day,len(rows),"종목 재무 검산",flush=True)
        batch=[]
        with ProcessPoolExecutor(max_workers=args.workers,initializer=setup,initargs=(data,)) as pool:
            results=pool.map(calculate,((data,r,day,cutoff) for r in rows),chunksize=3)
            for i,result in enumerate(results,1):
                batch.append((result["ticker"],result["cik"],result["asof"],VERSION,json.dumps(result,ensure_ascii=False,allow_nan=False)))
                if i<=10 or len(batch)>=20 or i==len(rows):
                    with db:
                        if args.latest:
                            db.executemany("DELETE FROM reviews WHERE ticker=? AND cik=?",((r[0],r[1]) for r in batch))
                        db.executemany("INSERT OR REPLACE INTO reviews VALUES(?,?,?,?,?)",batch)
                    batch.clear()
                if i%250==0:
                    print(f"{i}/{len(rows)}",flush=True)
        db.commit()
        if args.latest and not args.ticker:
            active={(r["ticker"],r["cik"]) for r in roster}
            removed=set(db.execute("SELECT ticker,cik FROM reviews"))-active
            with db:
                db.executemany("DELETE FROM reviews WHERE ticker=? AND cik=?",removed)
        elif not args.latest:
            audit_current(data,db,day,args.ticker)
        print(f"완료 {len(rows)}/{len(rows)}",flush=True)


if __name__=="__main__":
    main()
