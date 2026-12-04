"""Refresh the latest periods for companies whose income statement reconciles to a different revenue concept."""
import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import FACT_FIELDS,_csv,_write_csv,_write_json,_read_json
from statement_revenue import live_observations,manifest
from tools.collect_research_filings import get


def collect(data):
    config=manifest(data)
    rules=config.get("rules",{})
    custom={r["cik"] for r in _csv(data/"bank_statement_targets.csv")}
    if custom:
        from tools.collect_bank_statement_faces import collect as collect_bank_statements
        collect_bank_statements(data)
    pilots="821026 1820953 109380 887343 700564".split()
    subjects=sorted((set(config.get("corrected",{})) & rules.keys())-custom,key=lambda c:pilots.index(c) if c in pilots else len(pilots))
    pace=threading.Lock()
    next_request=0
    def load(cik):
        nonlocal next_request
        folder=data/cik
        state=folder/"statement_revenue_checked.json"
        if time.time()-_read_json(state).get("time",0)<86400:return
        ns={}
        for tag in rules[cik]["tags"]:
            taxonomy="ifrs-full" if tag=="Revenue" else "us-gaap"
            with pace:
                time.sleep(max(0,next_request-time.monotonic()))
                next_request=time.monotonic()+.85
            try:
                doc=json.loads(get(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik.zfill(10)}/{taxonomy}/{tag}.json"))
            except requests.HTTPError as exc:
                if exc.response.status_code==404:return
                raise
            if int(doc["cik"])!=int(cik) or doc["tag"]!=tag:raise ValueError("SEC concept identity mismatch")
            ns[tag]=doc
        rows=live_observations({"facts":{"source":ns}},cik,data)
        if rows:_write_csv(folder/"statement_revenue.csv",FACT_FIELDS,rows)
        _write_json(state,{"time":time.time(),"rows":len(rows)})
    failed=[]
    def one(cik):
        try:load(cik)
        except (requests.RequestException,ValueError,RuntimeError,OSError) as exc:
            failed.append(cik)
            print(cik,str(exc)[:140],flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(one,subjects))
    print("SEC statement refresh",len(subjects),"issuers",len(failed),"transient failures",flush=True)
    return bool(failed)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    sys.exit(collect(parser.parse_args().data))
