"""Fetch recent primary disclosures and linked exhibits for potential minerals issuers."""
import argparse
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import minerals
from filing_research import open_store
from tools import collect_research_filings as filings


def run(data,cache):
    names=minerals.candidates(data)
    pilots="USAR CRML TREO NB NEXM HYMC AYA AUGO PPTA RGLD VOXR SSRM SGML IONR ATLX CENX KALU AEC EU TMC LGO USGO USAU ABAT AQMS AREC IPX GSM".split()
    rank={s:i for i,s in enumerate(pilots)}
    with open_store(data) as db:
        tasks=[]
        for cik,sym in sorted(names.items(),key=lambda x:(rank.get(x[1],999),x[1])):
            forms=list(db.execute("SELECT * FROM filings WHERE cik=? AND active=1 ORDER BY filed DESC",(cik,)))
            annual=next((x for x in forms if x["form"] in {"10-K","20-F","40-F"}),None)
            quarter=next((x for x in forms if x["form"]=="10-Q" or (x["form"]=="6-K" and
                 any(term in x["description"].lower() for term in ("interim","quarter","financial results","production results")))),None)
            for rec in (annual,quarter):
                if rec and (rec["status"]!="reviewed" or (rec["form"]=="40-F" and not db.execute(
                     "SELECT 1 FROM exhibit_scan WHERE accession=?",(rec["accession"],)).fetchone())):
                    tasks.append(dict(rec))
    cache.mkdir(parents=True,exist_ok=True)
    print("minerals candidates",len(names),"filings due",len(tasks),flush=True)
    # The main background collector remains active. This focused supplement
    # adds at most one SEC request per second across its threads.
    lock=threading.Lock()
    next_request=0.0
    ordinary=filings.get
    def paced(url):
        nonlocal next_request
        with lock:
            time.sleep(max(0,next_request-time.monotonic()))
            next_request=time.monotonic()+1.05
        return ordinary(url)
    filings.get=paced
    try:
        filings.batch(lambda r:filings.fetch_doc(data,cache,r),tasks,3,"mineral filings")
    finally:
        filings.get=ordinary
    from tools.build_mineral_roles import build
    build(data)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data",type=Path,default=ROOT/"data")
    p.add_argument("--cache",type=Path,default=ROOT/".cache"/"filing-research"/"texts")
    args=p.parse_args()
    run(args.data,args.cache)
