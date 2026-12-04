"""Collect atypically tagged bank income statement totals from the original SEC filings."""
import argparse
import csv
import gzip
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from market_data import FACT_FIELDS,_csv,_write_csv
from statement_revenue import BANK,BANK_NET,BANK_OTHER,BANK_SICS,face_rule,inline_bank_rows
from tools.collect_research_filings import get


def plan(folder,data):
    if (folder/"python").exists():sys.path.insert(0,str(folder/"python"))
    import duckdb
    db=duckdb.connect();db.execute("set threads=2");db.execute("set memory_limit='700MB'")
    for table in ("pre","sub"):
        db.read_parquet([str(p) for p in folder.glob("fsd-"+table+"-*.parquet")]).create_view(table)
    registry={r["cik"] for r in _csv(data/"universe.csv") if r.get("cik")}
    db.execute("CREATE TABLE roster(cik VARCHAR PRIMARY KEY)")
    db.executemany("INSERT INTO roster VALUES (?)",[(c,) for c in registry])
    db.execute("""CREATE TEMP TABLE face AS SELECT p.adsh,s.cik,s.filed,s.form,p.tag,p.plabel,p.version,s.instance
        FROM pre p JOIN sub s USING(adsh) JOIN roster USING(cik) WHERE s.sic IN ? AND stmt='IS' AND inpth='0'
        AND s.form IN ('10-K','10-K/A','10-Q','10-Q/A') AND s.filed>='20150101'
        QUALIFY CAST(report AS INTEGER)=MIN(CAST(report AS INTEGER)) OVER (PARTITION BY p.adsh)""",[list(BANK_SICS)])
    import itertools
    query=db.execute("SELECT cik,adsh,filed,form,instance,tag,plabel,version FROM face WHERE tag IN ? ORDER BY cik,adsh",
                     [list(set(BANK_NET+BANK_OTHER))])
    rows=[]
    latest={}
    for (cik,acc,filed,form,instance),group in itertools.groupby(query.fetchall(),key=lambda r:r[:5]):
        details=list(group)
        tags=face_rule([(r[5],r[6]) for r in details],True)
        if tags:
            custom=any(r[5] in tags and r[7]==acc for r in details)
            if cik not in latest or latest[cik][0]<filed:latest[cik]=(filed,tags,custom)
            if tags!=BANK and custom:rows.append((cik,acc,filed,form,instance,tags))
    current={}
    for cik in latest:
        path=data.parent/".cache"/"filing-research"/"submissions"/(cik+".json.gz")
        if path.is_file():
            t=json.loads(gzip.decompress(path.read_bytes()))["filings"]["recent"]
            current[cik]={acc:(form,day,doc) for acc,form,day,doc in zip(t["accessionNumber"],t["form"],t["filingDate"],t["primaryDocument"])}
    for cik,(filed,tags,custom) in latest.items():
        if not custom or tags==BANK:continue
        for acc,(form,day,_) in current.get(cik,{}).items():
            if day.replace("-","")>filed and form in {"10-Q","10-K","10-Q/A","10-K/A"}:
                rows.append((cik,acc,day.replace("-",""),form,"",tags))
    jobs=[]
    for cik,acc,filed,form,instance,tags in rows:
        doc=current.get(cik,{}).get(acc,("","",""))[2]
        if not doc and instance.endswith("_htm.xml"):
            doc=instance.removesuffix("_htm.xml")+".htm"
        if not doc or "/" in doc or "\\" in doc:continue
        jobs.append(dict(cik=cik,acc=acc,filed=f"{filed[:4]}-{filed[4:6]}-{filed[6:8]}",tags="|".join(tags),form=form,
                  url=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{doc}"))
    if jobs:_write_csv(data/"bank_statement_targets.csv",list(jobs[0]),jobs)
    print("custom bank statements",len(jobs),"issuers",len({r["cik"] for r in jobs}),flush=True)


def collect(data,only=None):
    jobs=_csv(data/"bank_statement_targets.csv")
    if only:jobs=[j for j in jobs if j["cik"]==only]
    # A prior day may have added a filing since the presentation archive was built.
    by=defaultdict(list)
    for j in jobs:by[j["cik"]].append(j)
    for cik,issuer in by.items():
        latest=max(issuer,key=lambda r:r["filed"])
        src=data.parent/".cache"/"filing-research"/"submissions"/(cik+".json.gz")
        if not src.is_file():continue
        t=json.loads(gzip.decompress(src.read_bytes()))["filings"]["recent"]
        for acc,form,filed,doc in zip(t["accessionNumber"],t["form"],t["filingDate"],t["primaryDocument"]):
            if filed>latest["filed"] and form in {"10-Q","10-K","10-Q/A","10-K/A"} and "/" not in doc:
                jobs.append(dict(cik=cik,acc=acc,filed=filed,tags=latest["tags"],form=form,
                         url=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{doc}"))
    jobs.sort(key=lambda r:(r["cik"]!="1675644",r["cik"],-int(r["filed"].replace("-",""))))
    completed=missed=0
    for job in jobs:
        dest=data/job["cik"]/"bank_statement.csv"
        old=_csv(dest)
        if any(r["source"]==job["url"] for r in old):continue
        try:
            content=get(job["url"])
            records=inline_bank_rows(content,job["cik"],job,job["tags"].split("|"))
            if not records and tuple(job["tags"].split("|"))!=BANK:
                records=inline_bank_rows(content,job["cik"],job,BANK)
            if records:
                _write_csv(dest,FACT_FIELDS,[*old,*records]);completed+=1
            else:missed+=1
        except Exception as exc:
            print("bank filing",job["cik"],job["acc"],str(exc)[:100],flush=True);missed+=1
        time.sleep(.65)
    print("verified bank filings",completed,"unresolved",missed,flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--data",type=Path,default=ROOT/"data")
    p.add_argument("--source",type=Path,default=ROOT/".cache"/"roic");p.add_argument("--plan",action="store_true");p.add_argument("--cik")
    a=p.parse_args()
    if a.plan:plan(a.source,a.data)
    else:collect(a.data,a.cik)
