"""Precompute per-issuer quarterly CSVs from SEC Companyfacts Parquet snapshots.

Run with DuckDB installed and the source Parquet files and facts-tree.json in
the supplied folder. The dashboard itself uses only the resulting ZIP file.
"""
import csv
import hashlib
import io
import itertools
import json
import os
import sys
import zipfile
from contextlib import nullcontext
from datetime import date, timedelta
from pathlib import Path

import duckdb

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import ARCHIVE, FACT_FIELDS, FUND_FIELDS, TAGS, _csv, financial_rows
from roic_filings import statement_observations


def csv_bytes(fields,rows):
    buf=io.StringIO(newline="")
    writer=csv.DictWriter(buf,fields,extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode()


def build(directory, target=None):
    data=ROOT/"data"
    source="https://huggingface.co/datasets/DenyTranDFW/edgar_xbrl_companyfacts"
    package=json.loads((directory/"facts-tree.json").read_bytes())
    db=duckdb.connect()
    db.execute("SET threads=3")
    db.execute("SET memory_limit='1GB'")
    db.execute("SET temp_directory=?", [str(directory/"sort")])
    for table,file in (("us","Facts_UsGaap"),("international","Facts_IfrsFull"),("shares","EntityCommonStockSharesOutstanding")):
        path=directory/(file+".parquet")
        checksum=next(r["lfs"]["oid"] for r in package if r["path"]==path.name)
        with path.open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=checksum:
                raise ValueError(f"Checksum mismatch: {path}")
        db.read_parquet(str(path)).create_view(table)
    db.read_csv(str(data/"universe.csv"),all_varchar=True).create_view("securities")
    single=set()
    listing_file=directory/"cik-latest.parquet"
    if listing_file.is_file():
        db.read_parquet(str(listing_file)).create_view("sec_listings")
        single={r[0] for r in db.execute("""SELECT s.cik FROM securities s JOIN
            (SELECT cast(cik AS VARCHAR) AS cik,min(ticker) AS ticker FROM sec_listings
             WHERE ticker IS NOT NULL GROUP BY cik HAVING count(DISTINCT ticker)=1) x
            ON x.cik=s.cik AND x.ticker=s.ticker WHERE s.kind='보통주'""").fetchall()}
    db.execute("CREATE TABLE tags(metric TEXT, item TEXT, priority INTEGER)")
    db.executemany("INSERT INTO tags VALUES (?,?,?)",[(metric,item,i) for metric,tags in TAGS.items() for i,item in enumerate(tags.split())])
    min_end=(date.today()-timedelta(days=365*12+4)).isoformat()
    selection="""SELECT item,source_folder,accn,start,"end",filed,unit_type AS currency,val_dec,form FROM """
    # An EDGAR source_folder begins with CIK followed by a ten-digit issuer id.
    cursor=db.execute("""WITH raw AS ("""+selection+"us UNION ALL "+selection+"international"+"""
        UNION ALL SELECT 'EntityCommonStockSharesOutstanding',source_folder,accn,'' AS start,"end",filed,
                         unit,val_dec,form FROM shares),
        relevant AS (SELECT ltrim(substr(source_folder,4,10),'0') AS cik,metric,coalesce(start,'') AS start,
            "end",filed,currency,cast(val_dec AS DOUBLE) AS value,priority,accn,form
            FROM raw JOIN tags USING(item) WHERE "end">=? AND val_dec IS NOT NULL
            AND replace(form,'/A','') IN ('10-K','10-Q','20-F','40-F','6-K','8-K')
            AND (regexp_full_match(currency,'[A-Z]{3}') OR (metric='shares' AND currency='shares')
                 OR (metric='split' AND currency='pure')))
        SELECT * FROM relevant WHERE cik IN (SELECT cik FROM securities WHERE cik!='')
        QUALIFY row_number() OVER (PARTITION BY cik,metric,start,"end",filed,currency ORDER BY priority,accn DESC)=1
        ORDER BY cik,"end",filed""",[min_end])
    def stream():
        while batch:=cursor.fetchmany(16000):
            yield from batch
    manifest={"source":source,"issuers":{}}
    target=target or data/"financials_10y.zip"
    tmp=target.with_suffix(".building")
    face_file=directory/"roic_statements.zip"
    if not face_file.exists():
        face_file=data/"roic_statements.zip"
    with (zipfile.ZipFile(face_file) if face_file.exists() else nullcontext()) as face, \
         zipfile.ZipFile(tmp,"w",zipfile.ZIP_DEFLATED,compresslevel=4) as out:
        for cik,group in itertools.groupby(stream(),key=lambda r:r[0]):
            rows=[]
            latest=""
            domestic=False
            for _,metric,start,end,filed,currency,value,priority,accn,form in group:
                domestic=domestic or form in ("10-K","10-K/A")
                url=f"{ARCHIVE}/{cik}/{accn.replace('-','')}/{accn}-index.htm"
                rows.append(dict(metric=metric,start=start,end=end,filed=filed,currency=currency,
                                 value=value,priority=priority,source=url))
                if filed > latest:
                    latest=filed
            supplement=[r for r in _csv(data/cik/"supplemental_facts.csv") if r["filed"]<=latest]
            rows.extend(supplement)
            if face is not None:
                rows.extend(statement_observations(cik,directory,rows,face))
            fundamentals=financial_rows(rows,{}, {})
            if not fundamentals:
                continue
            manifest["issuers"][cik]=dict(last_period=fundamentals[-1]["date"],last_filed=latest,
                                          ordinary_single_class=domestic and cik in single,
                                          quarters=len(fundamentals))
            out.writestr(cik+"/fundamentals.csv",csv_bytes(FUND_FIELDS,fundamentals))
            out.writestr(cik+"/facts.csv",csv_bytes(FACT_FIELDS,rows))
        out.writestr("manifest.json",json.dumps(manifest))
    if not manifest["issuers"]:
        raise ValueError("No issuer quarters found")
    os.replace(tmp,target)
    print(len(manifest["issuers"]),"issuers;",sum(v["quarters"] for v in manifest["issuers"].values()),"quarterly records")


if __name__=="__main__":
    build(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv)>2 else None)
