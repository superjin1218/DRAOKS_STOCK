"""Collect a recent IPO business prospectus for issuers still lacking an annual filing."""
import argparse
import gzip
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from filing_research import open_store, register_filings, inspect_filing, IPO_FORMS, OTHER_BUSINESS_REPORTS
from tools.collect_research_filings import batch, fetch_doc
from market_data import _csv


def build(data):
    cache=data.parent/".cache"/"filing-research"
    with open_store(data) as db:
        annual={c for c, in db.execute("SELECT DISTINCT cik FROM filings WHERE active=1 AND priority=0")}
    roster={r["cik"]:r for r in _csv(data/"universe.csv") if r["cik"] and r["cik"] not in annual}
    for cik,row in roster.items():
        path=cache/"submissions"/(cik+".json.gz")
        if not path.is_file():continue
        sub=json.loads(gzip.decompress(path.read_bytes()))
        if str(sub.get("cik","")).lstrip("0")!=cik:continue
        register_filings(data,row,sub)
    with open_store(data) as db:
        docs=[dict(r) for r in db.execute("SELECT * FROM filings WHERE active=1 AND status!='reviewed' AND priority=1")
              if r["form"] in IPO_FORMS|OTHER_BUSINESS_REPORTS]
    checked=batch(lambda r:fetch_doc(data,cache/"texts",r),docs,2,"IPO business filings")
    with open_store(data) as db:
        cached=[dict(r) for r in db.execute("""SELECT * FROM filings f WHERE active=1 AND status='reviewed'
               AND form IN ('424B4','S-1','S-1/A','F-1','F-1/A') AND NOT EXISTS(
                 SELECT 1 FROM evidence e WHERE e.accession=f.accession AND category='business_description')""")]
    for r in cached:
        path=cache/"texts"/(r["accession"]+".json.gz")
        if path.exists():inspect_filing(data,r,json.loads(gzip.decompress(path.read_bytes())))
    return len(docs)-checked


def business_updates(data):
    cache=data.parent/".cache"/"filing-research"/"texts"
    with open_store(data) as db:
        docs=[dict(r) for r in db.execute("""SELECT * FROM filings WHERE active=1 AND status!='reviewed' AND
                 (form LIKE '8-K%' AND (items LIKE '%2.01%' OR items LIKE '%1.02%')
                 OR accession IN (SELECT accession FROM (
                   SELECT accession, row_number() OVER (PARTITION BY cik,priority ORDER BY filed DESC,accession DESC) pos
                   FROM filings WHERE active=1 AND form IN ('10-Q','10-Q/A','6-K','6-K/A'))
                   WHERE pos=1)) ORDER BY filed DESC""")]
    return len(docs)-batch(lambda r:fetch_doc(data,cache,r),docs,2,"latest interim and business changes")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    args=parser.parse_args()
    missing=build(args.data)+business_updates(args.data)
    if missing:raise RuntimeError(f"{missing} filing downloads require a retry")
