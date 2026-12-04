"""Collect Yahoo Finance's dated fundamentals and outstanding shares for missing current multiples."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import gzip
import json
from pathlib import Path
import sqlite3
import sys
import threading
import time

import requests

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import _atomic, _csv
from tools.collect_listing_closes import provider_symbol

URL="https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"
TYPES=("shares_out","quarterlyOrdinarySharesNumber","quarterlyMarketCap","quarterlyTotalRevenue",
       "quarterlyNetIncomeCommonStockholders","quarterlyCommonStockEquity","trailingTotalRevenue",
       "trailingNetIncomeCommonStockholders","annualTotalRevenue","annualNetIncomeCommonStockholders",
       "annualCommonStockEquity")
_local=threading.local()
_lock=threading.Lock()
_next=0


def path_for(data,ticker):
    return Path(data)/"yahoo_valuation"/(ticker+".json.gz")


def read(data,ticker):
    path=path_for(data,ticker)
    if not path.is_file():return {}
    try:
        return json.loads(gzip.decompress(path.read_bytes()))
    except (OSError,ValueError):
        return {}


def fetch(symbol,now):
    global _next
    if not hasattr(_local,"session"):
        _local.session=requests.Session()
        _local.session.headers["User-Agent"]="Mozilla/5.0"
    params=dict(symbol=symbol,type=",".join(TYPES),merge="false",period1=int((now-timedelta(days=760)).timestamp()),
                period2=int((now+timedelta(days=1)).timestamp()))
    for attempt in range(3):
        with _lock:
            time.sleep(max(0,_next-time.monotonic()))
            _next=time.monotonic()+.22
        response=_local.session.get(URL+symbol,params=params,timeout=20)
        if response.status_code==429:
            delay=response.headers.get("Retry-After","")
            with _lock:
                _next=max(_next,time.monotonic()+(int(delay) if delay.isdecimal() else 12*(attempt+1)))
            continue
        if response.status_code==404:
            return {},"HTTP 404"
        response.raise_for_status()
        result=response.json()["timeseries"]
        if result.get("error"):
            raise ValueError(str(result["error"]))
        output={}
        for row in result.get("result") or ():
            meta=row["meta"]
            if meta.get("symbol")!=[symbol] or len(meta.get("type",[]))!=1 or meta["type"][0] not in TYPES:
                raise ValueError("ticker or series did not match the Yahoo request")
            key=meta["type"][0]
            if key=="shares_out":
                output[key]=[[datetime.fromtimestamp(t,timezone.utc).date().isoformat(),value]
                             for t,value in zip(row.get("timestamp",()),row.get(key,()),strict=True) if value is not None]
            else:
                output[key]=[[x["asOfDate"],x.get("currencyCode") or "",x["reportedValue"]["raw"],x["periodType"]]
                             for x in row.get(key,[]) if x and x.get("reportedValue",{}).get("raw") is not None]
        return output,"ok" if any(output.values()) else "empty"
    return {},"HTTP 429"


def refresh(data, tickers=(), max_age=20):
    db=Path(data)/"latest_listing_financials.sqlite3"
    needs=set(tickers)
    if not tickers and db.is_file():
        with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as con:
            keys=" OR ".join(f"json_extract(payload,'$.metrics.{key}.status') IN ('자료 부족','검산 보류')" for key in ("per","psr","pbr"))
            needs.update(t for t, in con.execute(f"SELECT ticker FROM reviews WHERE {keys}"))
    roster=[r for r in _csv(Path(data)/"universe.csv") if r["ticker"] in needs]
    now=datetime.now(timezone.utc)

    def collect(item):
        ticker=item["ticker"]
        old=read(data,ticker)
        if old.get("cik")==item["cik"] and now.timestamp()-old.get("checked",0)<max_age*3600 and old.get("status") in {"ok","empty","HTTP 404"}:
            return "cached"
        symbol=provider_symbol(ticker)
        try:
            series,status=fetch(symbol,now)
        except (OSError,ValueError,KeyError,requests.RequestException) as exc:
            status=type(exc).__name__
            response=getattr(exc,"response",None)
            if response is not None:status=f"HTTP {response.status_code}"
            series={}
        record=dict(cik=item["cik"],ticker=ticker,symbol=symbol,checked=now.timestamp(),status=status,series=series)
        if status!="ok" and old.get("cik")==item["cik"] and old.get("status")=="ok":
            record={**old,"last_attempt":now.timestamp(),"last_status":status}
        _atomic(path_for(data,ticker),gzip.compress(json.dumps(record,allow_nan=False,separators=(",",":")).encode(),compresslevel=1))
        return status

    count=Counter()
    print(len(roster),"Yahoo Finance",flush=True)
    with ThreadPoolExecutor(max_workers=5) as pool:
        for i,status in enumerate(pool.map(collect,roster),1):
            count[status]+=1
            if i%200==0:print(i,len(roster),dict(count),flush=True)
    print(len(roster),dict(count),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--ticker",action="append",default=[])
    parser.add_argument("--max-age",type=int,default=20)
    args=parser.parse_args()
    refresh(args.data,args.ticker,args.max_age)
