"""Index verified SEC FSDS annual submissions, preferring exact EDGAR submissions report dates."""
import csv
import gzip
import hashlib
import json
import os
import sys
from pathlib import Path
import duckdb

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from fiscal_periods import ANNUAL_FORMS,FIELDS,submissions
from market_data import _csv


def build(source,submission_dir,target):
    files=[]
    manifest=json.loads((source/"fsd-sub.json").read_bytes())
    for info in manifest:
        name=Path(info["path"]).name
        if not "2014q1"<=name<="2026q3.parquet":continue
        path=source/("fsd-sub-"+name)
        with path.open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=info["lfs"]["oid"]:raise ValueError(name)
        files.append(str(path))
    issuers={r["cik"] for r in _csv(ROOT/"data"/"universe.csv") if r["cik"]}
    table=duckdb.read_parquet(files,union_by_name=True).project("adsh,cik,form,period,fy,filed")
    def iso(s):
        s=str(s);return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s)==8 and s.isdigit() else ""
    headers={}
    for acc,cik,form,period,fy,filed in table.fetchall():
        cik=str(cik).lstrip("0");end=iso(period);filed=iso(filed)
        if cik in issuers and form and form.removesuffix("/A") in ANNUAL_FORMS and end and filed:
            headers[acc]=dict(cik=cik,accession=acc,end=end,fy=fy,filed=filed,precision="month")
    for cik in issuers:
        path=submission_dir/(cik+".json.gz")
        if not path.exists():continue
        with gzip.open(path,"rt",encoding="utf8") as f:doc=json.load(f)
        if str(doc.get("cik","")).lstrip("0")!=cik:continue
        for r in submissions(cik,doc.get("filings",{}).get("recent",{})):
            acc=r["accession"];r["fy"]=headers.get(acc,{}).get("fy","");headers[acc]=r
    tmp=target.with_suffix(".building")
    with gzip.open(tmp,"wt",encoding="utf8",newline="") as f:
        w=csv.DictWriter(f,FIELDS);w.writeheader();w.writerows(sorted(headers.values(),key=lambda r:(r["cik"],r["end"],r["filed"])))
    os.replace(tmp,target)
    print(len(files),"verified FSDS files",len(headers),"annual filings",len({r["cik"] for r in headers.values()}),"issuers")

if __name__=="__main__":
    build(Path(sys.argv[1]),Path(sys.argv[2]),ROOT/"data"/"fiscal_filings.csv.gz")
