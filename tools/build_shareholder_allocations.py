"""Index nonzero issuer-reported basic participating-security allocations for the Nasdaq roster."""
import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import _csv,_csv_bytes
from shareholder_eps import ALLOCATION_TAGS,FLAG_FIELDS

def build(base,raw,target):
    import duckdb
    tree=raw.parent/"facts-tree.json"
    with raw.open("rb") as stream:
        digest=hashlib.file_digest(stream,"sha256").hexdigest()
    if tree.is_file():
        listed=next(r for r in json.loads(tree.read_text(encoding="utf-8-sig")) if r["path"]==raw.name)
        if digest!=listed["lfs"]["oid"]:raise ValueError("SEC companyfacts mirror SHA-256 mismatch")
    conn=duckdb.connect()
    conn.execute("SET threads=2")
    conn.execute("CREATE TABLE symbols(cik VARCHAR PRIMARY KEY)")
    conn.executemany("INSERT INTO symbols VALUES (?)",[(k,) for k in {r["cik"] for r in _csv(base/"universe.csv") if r["cik"]}])
    query="""SELECT ltrim(substr(source_folder,4,10),'0') AS cik,start,"end",filed,unit_type,accn,min(item) AS concept
        FROM read_parquet(?) WHERE item IN (SELECT unnest(?)) AND start IS NOT NULL AND val_dec<>0
        AND regexp_full_match(unit_type,'[A-Z]{3}') AND "end">='2014-01-01' AND "end"<=filed
        AND replace(form,'/A','') IN ('10-K','10-Q','20-F','40-F','6-K','8-K')
        AND ltrim(substr(source_folder,4,10),'0') IN (SELECT cik FROM symbols)
        GROUP BY ALL ORDER BY cik,start,"end",filed,accn"""
    rows=conn.execute(query,[str(raw),sorted(ALLOCATION_TAGS)]).fetchall()
    fd,path=tempfile.mkstemp(suffix=".building",dir=target.parent);os.close(fd)
    try:
        count=0
        with zipfile.ZipFile(path,"w",compression=zipfile.ZIP_DEFLATED) as out:
            for cik,items in itertools.groupby(rows,key=lambda x:x[0]):
                facts=[]
                for _,s,e,fil,u,a,t in items:
                    url=f"https://www.sec.gov/Archives/edgar/data/{cik}/{a.replace('-','')}/{a}-index.htm"
                    facts.append(dict(start=s,end=e,filed=fil,currency=u,source=url,concept=t))
                out.writestr(f"{cik}/facts.csv",_csv_bytes(FLAG_FIELDS,facts));count+=1
            out.writestr("manifest.json",json.dumps(dict(issuers=count,observations=len(rows),source=raw.name,
                sha256=digest,concepts=sorted(ALLOCATION_TAGS),
                mirror="https://huggingface.co/datasets/DenyTranDFW/edgar_xbrl_companyfacts")))
        os.replace(path,target)
    finally:
        if os.path.exists(path):os.unlink(path)
    print("issuers",count,"disclosures",len(rows))

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data",type=Path,default=ROOT/"data")
    p.add_argument("--raw",type=Path,required=True)
    p.add_argument("--dest",type=Path)
    args=p.parse_args();build(args.data,args.raw,args.dest or args.data/"shareholder_allocations.zip")
