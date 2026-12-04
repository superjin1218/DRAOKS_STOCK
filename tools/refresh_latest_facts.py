"""Refresh SEC companyfacts for unrepresented periods and newly filed results."""
import argparse
import gzip
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import requests

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from filing_window import NAME
from market_data import FACT_FIELDS, _atomic, _csv, _csv_bytes, _write_json, _read_json, extract_facts
from sec_bulk import live_path, verify_companyfacts
from statement_revenue import live_observations
from tools.collect_research_filings import get
import sqlite3


def refresh(data):
    roster={r["cik"] for r in _csv(data/"universe.csv") if r["cik"]}
    coverage={r["cik"]:r for r in _csv(data/"sec_companyfacts"/"coverage.csv")}
    today=date.today()
    recent=(today-timedelta(days=14)).isoformat()
    floor=(today-timedelta(days=400)).isoformat()
    work={}
    path=data/NAME
    if not path.is_file():
        return False
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        records=db.execute("""SELECT issuer,form,filed,period,accession FROM filings
            WHERE filed>=? AND (form IN ('10-Q','10-K','20-F','40-F','10-Q/A','10-K/A','20-F/A','40-F/A')
                 OR (filed>=? AND form IN ('6-K','6-K/A')))""",(floor,recent))
        for cik,form,filed,period,accession in records:
            prior=coverage.get(cik,{})
            older=prior.get("latest_standard_flow","")
            if cik in roster and (filed>=recent or (form not in ("6-K","6-K/A") and older<period<=filed)):
                work[cik]=max(work.get(cik,("", "")),(filed,accession))
    research=data/"filing_research.sqlite3"
    if research.is_file():
        with closing(sqlite3.connect(research.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            for cik,filed,accession in db.execute("""SELECT cik,filed,accession FROM filings
                WHERE active=1 AND filed>=? AND form IN ('8-K','8-K/A') AND items LIKE '%2.02%'""",(recent,)):
                if cik in roster:
                    work[cik]=max(work.get(cik,("", "")),(filed,accession))
    def one(cik):
        dest=live_path(data,cik)
        receipt=dest.with_suffix(".json")
        stamp=_read_json(receipt)
        if stamp.get("accession")==work[cik][1] and time.time()-stamp.get("time",0)<86400:
            return "cached"
        try:
            url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json"
            raw=get(url)
            doc=json.loads(raw)
            verify_companyfacts(doc,cik,lambda: json.loads(get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json")))
            rows=extract_facts(doc,cik)+live_observations(doc,cik,data)
            if rows:
                _atomic(dest,gzip.compress(_csv_bytes(FACT_FIELDS,rows),compresslevel=1,mtime=0))
            result="updated" if rows else "no_standard_facts"
        except requests.HTTPError as exc:
            if exc.response.status_code!=404:
                print(cik,"SEC HTTP",exc.response.status_code,flush=True)
                return "retry"
            result="no_standard_facts"
        except (OSError,ValueError,RuntimeError,requests.RequestException) as exc:
            print(cik,type(exc).__name__,flush=True)
            return "retry"
        _write_json(receipt,dict(accession=work[cik][1],time=time.time(),status=result))
        return result

    from collections import Counter
    counts=Counter()
    subjects=sorted(work,key=work.get,reverse=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for index,status in enumerate(pool.map(one,subjects),1):
            counts[status]+=1
            if index%100==0:
                print(index,len(subjects),dict(counts),flush=True)
    print(len(subjects),dict(counts),flush=True)
    return bool(counts["retry"])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    sys.exit(refresh(parser.parse_args().data))
