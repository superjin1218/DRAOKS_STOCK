"""Build the read-only CSV archive from verified annual SEC ownership Parquet files.

Usage: python tools/build_insider_baseline.py <download-directory>
The directory must contain ownership-manifest.json and insider_{transactions,filings}-YYYY.parquet.
Only this offline builder requires DuckDB.
"""
import csv
import hashlib
import io
import itertools
import json
import os
import sys
import zipfile
from datetime import date
from pathlib import Path

import duckdb

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import TX_FIELDS, _combine_insiders


def build(directory):
    data=ROOT/"data"
    manifest=json.loads((directory/"ownership-manifest.json").read_bytes())
    today=date.fromisoformat(manifest["generatedAt"][:10])
    cutoff=today.replace(year=today.year-5)
    tables={}
    for table in ("insider_filings","insider_transactions"):
        paths=[]
        for item in manifest["tables"][table]["manifests"]:
            year=item["year"]
            if not cutoff.year <= year <= today.year:
                continue
            path=directory/f"{table}-{year}.parquet"
            if hashlib.sha256(path.read_bytes()).hexdigest()!=item["files"][0]["sha256"]:
                raise ValueError(f"Snapshot checksum mismatch: {path}")
            paths.append(str(path))
        tables[table]=paths
    db=duckdb.connect()
    for table,paths in tables.items():
        db.read_parquet(paths,union_by_name=True).create_view(table)
    db.read_csv(str(data/"universe.csv"),all_varchar=True).create_view("securities")
    db.execute("""CREATE TEMP TABLE filings AS
        SELECT ltrim(f.issuerCik,'0') AS cik,accession,formType,max(filingDate) AS filed,
            max(dateOfOriginalSubmission) AS original,
            string_agg(DISTINCT ownerCik,',' ORDER BY ownerCik) AS owner_ids,
            string_agg(DISTINCT ownerName,', ' ORDER BY ownerName) AS owners,
            string_agg(DISTINCT coalesce(officerTitle, CASE WHEN isDirector THEN 'Director'
                WHEN isTenPercentOwner THEN '10% owner' WHEN isOfficer THEN 'Officer' END),', ') AS role
        FROM insider_filings f WHERE f.formType IN ('4','4/A','5','5/A')
        AND ltrim(f.issuerCik,'0') IN (SELECT cik FROM securities WHERE cik!='')
        GROUP BY ALL""")
    last_filing=str(db.execute("SELECT max(filed) FROM filings").fetchone()[0])
    coverage=db.execute("""SELECT DISTINCT regexp_extract(rawArchiveKey,'datasets/([0-9]{4}q[1-4])/',1)
        FROM insider_filings WHERE rawArchiveKey LIKE '%/datasets/%' ORDER BY 1""").fetchall()
    last_quarter=max(x[0] for x in coverage if x[0])
    quarter_end=last_quarter[:4]+("-03-31","-06-30","-09-30","-12-31")[int(last_quarter[-1])-1]
    result={"complete_quarter_end":quarter_end,"last_filing":last_filing,"generated_at":manifest["generatedAt"],
            "source":"https://huggingface.co/datasets/austin-starks/sec-ownership-disclosures",
            "issuers":{}}
    # Aggregate owners at the filing level before joining to avoid counting joint filings twice.
    cursor=db.execute("""SELECT f.cik,f.accession,f.formType,f.filed,f.original,f.owner_ids,f.owners,f.role,
               t.transactionDate,t.transactionCode,t.securityTitle,t.shares,t.pricePerShare
        FROM filings f LEFT JOIN insider_transactions t ON t.accession=f.accession
           AND t.rowKind='nonderiv' AND t.transactionCode IN ('P','S')
           AND ltrim(t.issuerCik,'0')=f.cik
        ORDER BY f.cik,f.filed,f.accession""")
    def stream():
        while batch:=cursor.fetchmany(10000):
            yield from batch
    temporary=data/"insiders_5y.building"
    with zipfile.ZipFile(temporary,"w",zipfile.ZIP_DEFLATED,compresslevel=7) as out:
        for cik,group in itertools.groupby(stream(),key=lambda x:x[0]):
            reports=[]
            for accession,records in itertools.groupby(group,key=lambda x:x[1]):
                transactions=[]
                for _,_,form,filed,original,owner_ids,owners,role,day,code,security,shares,price in records:
                    if day and code:
                        url=f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-','')}/{accession}-index.htm"
                        transactions.append(dict(date=str(day),code=code,security=security or "",owner=owners or "",
                            role=role or "",shares=shares,price=price,amount=shares*price if shares is not None and price is not None else None,source=url))
                reports.append(dict(form=form,filed=str(filed),original=str(original) if original else "",
                    owner_ids=(owner_ids or "").split(","),rows=transactions))
            transactions,pending=_combine_insiders(reports,cutoff.isoformat())
            buf=io.StringIO(newline="")
            writer=csv.DictWriter(buf,TX_FIELDS,extrasaction="ignore")
            writer.writeheader()
            writer.writerows(transactions)
            out.writestr(cik+".csv",buf.getvalue().encode())
            result["issuers"][cik]={"rows":len(transactions),"amendments_pending":bool(pending),
                                    "first_filing":min(r["filed"] for r in reports)}
        out.writestr("manifest.json",json.dumps(result,ensure_ascii=False))
    os.replace(temporary,data/"insiders_5y.zip")
    print(len(result["issuers"]),"issuers;",sum(r["rows"] for r in result["issuers"].values()),"transactions;",last_filing)


if __name__=="__main__":
    build(Path(sys.argv[1]))
