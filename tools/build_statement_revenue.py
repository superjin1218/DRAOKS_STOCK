"""Build income-statement revenue corrections from SEC Companyfacts and SEC presentation rows."""
import csv
import hashlib
import io
import itertools
import json
import os
import sys
import zipfile
from collections import Counter
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from statement_revenue import SALES,BANK_NET,BANK_OTHER,BANK_SICS,PRIORITY,face_rule
from market_data import FACT_FIELDS,_csv


def build(folder,data):
    if (folder/"python").is_dir():sys.path.insert(0,str(folder/"python"))
    import duckdb
    db=duckdb.connect()
    db.execute("set threads=3")
    db.execute("set memory_limit='1GB'")
    db.read_csv(str(data/"universe.csv"),all_varchar=True).create_view("roster")
    hashes={}
    def checked(path,expected):
        with path.open("rb") as f:
            digest=hashlib.file_digest(f,"sha256").hexdigest()
        if expected and digest!=expected:raise ValueError(f"SEC dataset checksum mismatch at {path}")
        hashes[path.name]=digest
    for table in ("pre","sub"):
        meta={Path(v["path"]).name:v for v in json.loads((folder/f"fsd-{table}.json").read_bytes())}
        paths=sorted(folder.glob(f"fsd-{table}-*.parquet"))
        if not paths:raise ValueError("Missing SEC presentation or submission headers")
        for p in paths:checked(p,meta[p.name[8:]]["lfs"]["oid"])
        db.read_parquet([str(p) for p in paths]).create_view(table)
    stamps={Path(v["path"]).name:v for v in json.loads((folder/"facts-tree.json").read_bytes())}
    for tag,path in (("us","Facts_UsGaap.parquet"),("foreignfacts","Facts_IfrsFull.parquet")):
        p=folder/path;checked(p,stamps[path]["lfs"]["oid"]);db.read_parquet(str(p)).create_view(tag)
    tags=tuple(dict.fromkeys((*SALES,*BANK_NET,*BANK_OTHER)))
    db.execute("""create temp table faces as select p.adsh,s.cik,s.sic,s.filed,p.report,p.tag,p.plabel
        from pre p join sub s using(adsh) where stmt='IS' and inpth='0' and s.cik in (select cik from roster)
        and s.form in ('10-K','10-K/A','10-Q','10-Q/A','20-F','20-F/A','40-F','40-F/A','6-K')
        qualify cast(report as int)=min(cast(report as int)) over(partition by p.adsh)""")
    faces={};latest={}
    q=db.execute("select adsh,cik,sic,filed,tag,plabel from faces where tag in ? order by adsh", [list(tags)])
    for identity,lines in itertools.groupby(q.fetchall(),key=lambda r:r[:4]):
        acc,cik,sic,filed=identity
        bank=str(sic) in BANK_SICS
        rule=face_rule([r[4:] for r in lines],bank)
        faces[acc]=rule
        if rule and (cik not in latest or latest[cik][0]<filed):
            latest[cik]=(filed,rule,acc)
    raw="""select ltrim(substr(source_folder,4,10),'0') cik,accn,start,"end",filed,unit_type,item,cast(val_dec as double) val
        from {} where item in ? and start is not null and "end">='2014-01-01' and filed>="end"
        and val_dec is not null and regexp_full_match(unit_type,'[A-Z]{{3}}')
        and form in ('10-K','10-K/A','10-Q','10-Q/A','20-F','20-F/A','40-F','40-F/A','6-K')"""
    q=db.execute("with x as ("+raw.format("us")+" union all "+raw.format("foreignfacts")+
        ") select * from x where cik in (select cik from roster) order by cik,accn,start,\"end\",filed,unit_type",[list(tags),list(tags)])
    def stream():
        while rows:=q.fetchmany(25000):yield from rows
    dest=data/"statement_revenue.zip";tmp=dest.with_suffix(".building")
    corrected={};examples=Counter();periods=set();changes={}
    with zipfile.ZipFile(tmp,"w",zipfile.ZIP_DEFLATED,compresslevel=4) as z:
        for cik,issuer in itertools.groupby(stream(),key=lambda r:r[0]):
            result=[];changed=0
            direct=_csv(data/cik/"bank_statement.csv")
            baseline={};verified=set()
            for key,quoted in itertools.groupby(issuer,key=lambda r:r[1:6]):
                acc,s,e,filed,unit=key
                rule=faces.get(acc)
                if rule is None and cik in latest and filed.replace("-","")>=latest[cik][0]:rule=latest[cik][1]
                values={r[6]:r[7] for r in quoted}
                old=next((values[t] for t in SALES if t in values),None)
                if direct:baseline[(s,e,filed,unit)]=old
                if not rule:continue
                if any(t not in values for t in rule):continue
                total=sum(values[t] for t in rule)
                if old!=total:
                    verified.add((s,e,filed,unit))
                    changed+=1;periods.add((cik,s,e));examples[" + ".join(rule)]+=1
                    row=dict(cik=cik,start=s,end=e,filed=filed,currency=unit,previous=old,verified=total,
                             concepts=" + ".join(rule),source=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-','')}/{acc}-index.htm")
                    evidence=acc if acc in faces else latest[cik][2]
                    row["income_statement_source"]=f"https://www.sec.gov/Archives/edgar/data/{cik}/{evidence.replace('-','')}/{evidence}-index.htm"
                    if cik not in changes or (e,filed,s)>(changes[cik]["end"],changes[cik]["filed"],changes[cik]["start"]):
                        changes[cik]=row
                result.append(dict(metric="revenue",start=s,end=e,filed=filed,currency=unit,value=total,
                                   priority=PRIORITY if acc in faces else PRIORITY+1,
                                   source=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-','')}/{acc}-index.htm"))
            for observed in direct:
                key=tuple(observed[k] for k in ("start","end","filed","currency"))
                old=baseline.get(key);total=float(observed["value"])
                result.append(observed)
                if old==total or key in verified:continue
                s,e,filed,unit=key
                verified.add(key);changed+=1;periods.add((cik,s,e));examples["SEC inline bank statement"]+=1
                row=dict(cik=cik,start=s,end=e,filed=filed,currency=unit,previous=old,verified=total,
                         concepts="SEC inline bank statement",source=observed["source"],income_statement_source=observed["source"])
                if cik not in changes or (e,filed,s)>(changes[cik]["end"],changes[cik]["filed"],changes[cik]["start"]):
                    changes[cik]=row
            if changed:
                buf=io.StringIO(newline="");w=csv.DictWriter(buf,FACT_FIELDS);w.writeheader();w.writerows(result)
                z.writestr(cik+"/revenue.csv",buf.getvalue());corrected[cik]=changed
        rules={c:dict(filed=f"{d[:4]}-{d[4:6]}-{d[6:8]}",tags=list(v),accession=acc) for c,(d,v,acc) in latest.items()}
        manifest=dict(corrected=corrected,rules=rules,periods=len(periods),filings=len(faces),methods=examples,sha256=hashes,
                      source="https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets")
        z.writestr("manifest.json",json.dumps(manifest))
        z.writestr("latest_corrections.json",json.dumps(changes))
    if not corrected:raise ValueError("No income statements reconciled")
    os.replace(tmp,dest)
    print(len(corrected),"corrected issuers,",len(periods),"issuer periods,",len(faces),"primary income statements inspected")


if __name__=="__main__":
    build(Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/".cache"/"roic",ROOT/"data")
