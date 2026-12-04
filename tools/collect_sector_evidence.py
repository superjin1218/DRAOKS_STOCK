"""Scan cached issuer documents for operating measures and explicit business activity."""
import argparse
import csv
import gzip
import hashlib
import json
import multiprocessing
import sqlite3
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import sector_watch as watch
from market_data import _write_csv


def read_document(job):
    path,url,cik,day,period,form,prior=job
    try:
        raw=gzip.decompress(Path(path).read_bytes())
        if prior is not None and b"market share" not in raw.lower():
            return url,cik,day,period,form,watch.VERSION,prior
        doc=json.loads(raw)
        if isinstance(doc,dict):
            if doc.get("url")!=url:return None
            doc=doc["blocks"]
        if not isinstance(doc,list) or not doc:return None
        if prior is None:rows=watch.extract(dict(form=form,cik=cik),doc)
        else:
            added={r["quote"]:r for r in watch.share_statements(doc)}
            rows=[r for r in json.loads(prior) if r["kind"]!="share" or r["quote"] not in added]+list(added.values())
        return (url,cik,day,period,form,watch.VERSION,json.dumps(rows,ensure_ascii=False))
    except (ValueError,OSError,KeyError,EOFError):
        return None


def publish(data,db,roster):
    from tools.review_listed_businesses import FIELDS
    labels={}
    for path in (*sorted(data.glob("*taxonomy.csv")),data/"product_taxonomy.csv"):
        with path.open(encoding="utf-8-sig",newline="") as stream:
            labels.update((r["code"],r.get("name_ko","")) for r in csv.DictReader(stream))
    roles={}; latest_annual={}; exits={}
    cutoff,until=watch.bounds()
    for cik,day in db.execute("SELECT cik,max(filed) FROM documents WHERE form in ('10-K','20-F','40-F') AND filed BETWEEN ? AND ? GROUP BY cik",(cutoff,until)):
        latest_annual[cik]=day
    for cik,day,url,rows in db.execute("SELECT cik,filed,url,signals FROM documents WHERE signals!='[]' AND filed BETWEEN ? AND ? ORDER BY filed,url",(cutoff,until)):
        for r in json.loads(rows):
            key=cik,r["key"]
            if cik not in roster:continue
            if r["kind"]=="exit":
                exits[key]=max(day,exits.get(key,""))
            if r["kind"]!="role" or r["key"] not in labels or day<latest_annual.get(cik,"") or not watch.current_role(r):continue
            roles[key]=dict(cik=cik,ticker=roster[cik],code=r["key"],detail=labels[r["key"]],scope="segment",stage=r["value"],date=day,quote=r["quote"],source=url)
    rows=[r for k,r in roles.items() if r["date"]>exits.get(k,"")]
    _write_csv(data/"watch_filing_roles.csv",FIELDS,sorted(rows,key=lambda r:(r["ticker"],r["code"])))
    return len(rows),len({r["cik"] for r in rows})


def main(data,workers):
    with (data/"universe.csv").open(encoding="utf-8-sig",newline="") as stream:
        roster={r["cik"] or r["ticker"]:r["ticker"] for r in reversed(list(csv.DictReader(stream)))}
    path=data/"filing_research.sqlite3"
    src=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
    db=watch.connection(data); cache=data.parent/".cache"/"filing-research"/"texts"
    # Version 2 adds annual-report business phrasing only. Non-annual measures
    # extracted with version 1 have identical inputs and rules.
    if watch.VERSION>=2:
        with db:db.execute("UPDATE documents SET version=2 WHERE version=1 AND replace(form,'/A','') NOT IN (SELECT value FROM json_each(?))",(json.dumps(sorted(watch.ANNUAL)),))
    if watch.VERSION>=4:
        with db:db.execute("UPDATE documents SET version=4 WHERE version=3 AND cik NOT IN (SELECT value FROM json_each(?))",(json.dumps(sorted(watch.DIALYSIS_PROVIDERS)),))
    done={r[0] for r in db.execute("SELECT url FROM documents WHERE version=?",(watch.VERSION,))}
    # Version 3 adds market share statements and preserves prior observations.
    prior=dict(db.execute("SELECT url,signals FROM documents WHERE version=2 AND cik NOT IN (SELECT value FROM json_each(?))",(json.dumps(sorted(watch.DIALYSIS_PROVIDERS)),)))
    f=list(src.execute("""SELECT accession,url,cik,filed,period,form FROM filings WHERE status='reviewed' AND filed BETWEEN ? AND ?
        ORDER BY CASE WHEN cik IN ('815097','1051627','1590560') THEN 0 WHEN form IN ('10-K','20-F','40-F') THEN 1 ELSE 2 END,filed DESC""",
        watch.bounds()))
    tasks=[]
    for acc,url,cik,day,period,form in f:
        if cik in roster and url not in done:tasks.append((str(cache/(acc+".json.gz")),url,cik,day,period,form,prior.get(url)))
    exhibits=src.execute("""SELECT f.accession,x.url,f.cik,f.filed,f.period,f.form FROM reviewed_exhibits x JOIN filings f USING(accession)
        WHERE x.status='reviewed' AND f.filed BETWEEN ? AND ? ORDER BY f.filed DESC""",watch.bounds())
    for acc,url,cik,day,period,form in exhibits:
        if cik not in roster or url in done:continue
        name=acc+".exhibit."+hashlib.sha256(url.encode()).hexdigest()[:14]+".json.gz"
        tasks.append((str(cache/name),url,cik,day,period,form,prior.get(url)))
    src.close()
    print(f"{len(roster)} issuers; {len(done)} cached checks; {len(tasks)} source documents to review",flush=True)
    batch=[]; valid=0; missing=0
    def save():
        with db:db.executemany("INSERT OR REPLACE INTO documents VALUES(?,?,?,?,?,?,?)",batch)
        batch.clear()
    try:
        with multiprocessing.Pool(workers) as pool:
            for i,r in enumerate(pool.imap_unordered(read_document,tasks,chunksize=16),1):
                if r is None:missing+=1
                else:batch.append(r);valid+=1
                if len(batch)>=200:save()
                if i%5000==0:
                    save()
                    if i==5000:publish(data,db,roster)
                    print(f"{i}/{len(tasks)} documents: {valid} read, {missing} unavailable",flush=True)
        save()
        print("current business roles and issuers",publish(data,db,roster),flush=True)
        print("reviewed documents/issuers",db.execute("SELECT count(*),count(DISTINCT cik) FROM documents WHERE version=?",(watch.VERSION,)).fetchone(),flush=True)
    finally:db.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--workers",type=int,default=3)
    args=parser.parse_args()
    main(args.data,args.workers)
