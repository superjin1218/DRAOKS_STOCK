"""Index all cached SEC primary texts and exhibits without fetching them a second time."""
import argparse
import csv
import gzip
import hashlib
import json
import sqlite3
import sys
from concurrent.futures import ProcessPoolExecutor
from itertools import islice
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import guidance
from insider_snapshot import window


def extract(job):
    cik,filed,acc,url,path,currency,previous=job
    try:
        if previous==(5,"") and guidance.PARSER_VERSION==6:
            return cik,url,acc,filed,6,""
        raw=gzip.decompress(path.read_bytes())
        if previous==(4,"") and guidance.PARSER_VERSION==6:
            lower=raw.lower()
            if b"cash runway" not in lower and b"sufficient to" not in lower:
                return cik,url,acc,filed,6,""
        blocks=json.loads(raw)
    except (OSError,ValueError):return None
    claims=guidance.passage_events(blocks,filed,url,currency,acc)
    return cik,url,acc,filed,guidance.PARSER_VERSION,json.dumps(claims,ensure_ascii=False) if claims else ""


def build(data,cache,workers):
    start,end=window()
    with (data/"universe.csv").open(encoding="utf-8-sig") as f:
        active={r["cik"] for r in csv.DictReader(f) if r["cik"]}
    currencies={}
    db=guidance._db(data)
    with sqlite3.connect((data/"filing_research.sqlite3").resolve().as_uri()+"?mode=ro",uri=True) as catalog:
        rows=catalog.execute("""SELECT cik,filed,accession,url,0 FROM filings WHERE status='reviewed' AND filed BETWEEN ? AND ?
          UNION ALL SELECT f.cik,f.filed,f.accession,e.url,1 FROM filings f JOIN reviewed_exhibits e USING(accession)
          WHERE e.status='reviewed' AND f.filed BETWEEN ? AND ? ORDER BY 5 DESC,2 DESC""",(start,end,start,end))
        done=set(db.execute("SELECT cik,url FROM documents WHERE version>=?",(guidance.PARSER_VERSION,)))
        upgrading={(c,u):(v,claims) for c,u,v,claims in db.execute("SELECT cik,url,version,claims FROM documents WHERE version IN (4,5)")}
        def jobs():
            for cik,filed,acc,url,exhibit in rows:
                if cik not in active or (cik,url) in done:continue
                name=acc+(".exhibit."+hashlib.sha256(url.encode()).hexdigest()[:14] if exhibit else "")+".json.gz"
                if cik not in currencies:
                    fin=data/cik/"fundamentals.csv"
                    currencies[cik]=None
                    if fin.is_file():
                        with fin.open(encoding="utf-8-sig") as f:
                            cc={r["currency"] for r in csv.DictReader(f) if r.get("currency")}
                        if len(cc)==1:currencies[cik]=cc.pop()
                yield cik,filed,acc,url,cache/name,currencies[cik],upgrading.get((cik,url))
        count=0
        pending=jobs()
        with ProcessPoolExecutor(max_workers=workers) as pool:
            while batch:=list(islice(pending,180)):
                values=[r for r in pool.map(extract,batch,chunksize=5) if r]
                db.executemany(guidance.UPSERT_DOCUMENT,values)
                db.commit()
                count+=len(values)
                if count//10000!=(count-len(values))//10000:print("guidance documents",count,flush=True)
        db.commit()
    print("documents, issuers with statements",db.execute("SELECT count(*),count(distinct case when claims!='' then cik end) FROM documents").fetchone(),flush=True)
    db.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--cache",type=Path,default=ROOT/".cache/filing-research/texts")
    parser.add_argument("--workers",type=int,default=5)
    args=parser.parse_args()
    build(args.data,args.cache,max(1,args.workers))
