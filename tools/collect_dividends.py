"""Check ex-dividend events for every active share class without downloading or caching its price history."""
import csv
import logging
import sys
import threading
import time
from pathlib import Path

import requests

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import yahoo_enabled
from shareholder import refresh_events


def collect(data,stop):
    if not yahoo_enabled():
        return
    with (data/"universe.csv").open(encoding="utf-8-sig",newline="") as f:
        tickers=[r["ticker"] for r in csv.DictReader(f)]
    def age(ticker):
        p=data/"dividends"/(ticker+".json")
        return p.stat().st_mtime if p.exists() else 0
    for ticker in sorted(tickers,key=age):
        if stop.is_set():
            break
        if time.time()-age(ticker)<22*3600:
            continue
        try:
            refresh_events(ticker,data)
            wait=1
        except requests.HTTPError as exc:
            code=exc.response.status_code
            wait=65 if code in {403,429} else 1
            logging.warning("Dividend events %s HTTP %s",ticker,code)
        except (OSError,ValueError,requests.RequestException) as exc:
            wait=2
            logging.warning("Dividend events %s %s",ticker,type(exc).__name__)
        stop.wait(wait)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    collect(parser.parse_args().data,threading.Event())
