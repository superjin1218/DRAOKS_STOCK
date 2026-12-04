"""Create per-issuer point-in-time SEC cash-flow fact CSVs and verify source hashes."""
import hashlib
import itertools
import json
import os
import sys
import zipfile
from datetime import date,timedelta
from pathlib import Path

import duckdb

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import _csv,_csv_bytes
from shareholder import TAGS,BALANCES,FIELDS,FISCAL_FIELDS,reconcile,fiscal_label


def build(directory,target):
    db=duckdb.connect()
    db.execute("SET threads=3")
    db.execute("SET memory_limit='950MB'")
    db.execute("SET temp_directory=?",[str(directory/"cash-sort")])
    tree={r["path"]:r.get("lfs",{}).get("oid","") for r in json.loads((directory/"facts-tree.json").read_bytes())}
    hashes={}
    for table,file in (("us","Facts_UsGaap.parquet"),("international","Facts_IfrsFull.parquet")):
        path=directory/file
        with path.open("rb") as f: hashes[file]=hashlib.file_digest(f,"sha256").hexdigest()
        if hashes[file]!=tree[file]: raise ValueError(f"SHA-256 mismatch: {file}")
        db.read_parquet(str(path)).create_view(table)
    securities=_csv(ROOT/"data"/"universe.csv")
    catalog={r["cik"]:0 for r in securities if r["cik"]}
    db.execute("CREATE TABLE catalog(cik VARCHAR)")
    db.executemany("INSERT INTO catalog VALUES (?)",[(c,) for c in catalog])
    db.execute("CREATE TABLE mapping(metric VARCHAR,item VARCHAR,priority INTEGER)")
    db.executemany("INSERT INTO mapping VALUES (?,?,?)",[(m,t,p) for m,aliases in (TAGS|BALANCES).items() for p,t in enumerate(aliases.split())])
    columns='source_folder,item,accn,form,fp,fy,unit_type,start,"end",filed,val_dec'
    con=db.execute(f"""WITH raw AS (SELECT {columns} FROM us UNION ALL SELECT {columns} FROM international),
        relevant AS (SELECT ltrim(substr(source_folder,4,10),'0') AS cik,metric,coalesce(start,'') AS start,"end",filed,unit_type AS currency,
            val_dec AS value,priority,accn,form,fp,fy FROM raw JOIN mapping USING (item) WHERE
            "end">=? AND "end"<=filed AND (regexp_full_match(unit_type,'[A-Z]{{3}}') OR (metric='preferred_issued' AND unit_type='shares')) AND val_dec IS NOT NULL
            AND replace(form,'/A','') in ('10-K','10-Q','20-F','40-F','6-K','8-K'))
        SELECT relevant.* FROM relevant JOIN catalog USING(cik) QUALIFY row_number() OVER
            (PARTITION BY cik,metric,start,"end",filed,currency ORDER BY priority,accn DESC)=1
        ORDER BY cik,"end",filed,metric""",[(date.today()-timedelta(days=4550)).isoformat()])
    def stream():
        while batch:=con.fetchmany(30000):yield from batch
    tmp=target.with_suffix(".building"); counts={}
    with zipfile.ZipFile(tmp,"w",zipfile.ZIP_DEFLATED,compresslevel=4) as out:
        for cik,group in itertools.groupby(stream(),key=lambda r:r[0]):
            rows=[];labels={}
            for _,m,s,e,filed,c,v,p,acc,form,fp,fy in group:
                if bool(s)!=(m in TAGS):continue
                url=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-','')}/{acc}-index.htm"
                year=fiscal_label(s,e,filed,form,fp,fy)
                if year and (e not in labels or filed<labels[e]["filed"]):
                    labels[e]=dict(end=e,fiscal_year=year,filed=filed,source=url)
                rows.append(dict(metric=m,start=s,end=e,filed=filed,currency=c,value=v,priority=p,source=url))
            rows=reconcile(rows,cik)
            if not rows:continue
            for r in rows:counts[r["metric"]]=counts.get(r["metric"],0)+1
            catalog[cik]=len(rows)
            out.writestr(f"{cik}/facts.csv",_csv_bytes(FIELDS,rows))
            if labels:out.writestr(f"{cik}/fiscal_years.csv",_csv_bytes(FISCAL_FIELDS,labels.values()))
        manifest=dict(catalog=catalog,counts=counts,sha256=hashes,created=date.today().isoformat(),
                      source="https://huggingface.co/datasets/DenyTranDFW/edgar_xbrl_companyfacts")
        out.writestr("manifest.json",json.dumps(manifest))
    if not counts:raise ValueError("No verified SEC cash-flow facts")
    os.replace(tmp,target)
    print("issuers checked",len(catalog),"with source data",sum(bool(n) for n in catalog.values()),"facts",sum(counts.values()))


if __name__=="__main__":
    build(Path(sys.argv[1]),ROOT/"data"/"shareholder_10y.zip")
