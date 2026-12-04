"""Match local SEC structured releases to the exact issuer, accession and date in the filing register."""
import csv
import gzip
import re
from contextlib import closing
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from filing_window import NAME,bounds,connection,initialize,publish_totals

SEC=re.compile(r"https://www\.sec\.gov/Archives/edgar/data/(\d+)/(\d{18})/(\d{10}-\d{2}-\d{6})-index\.htm[l]?$",re.I)


def ownership_rows(path,start,end):
    with closing(connection(path,readonly=True)) as db:
        fields={r["name"] for r in db.execute("PRAGMA table_info(forms)")}
        identifier="issuer" if "issuer" in fields else "''"
        for acc,day,source,issuer in db.execute(f"SELECT accession,filed,source,{identifier} FROM forms WHERE filed BETWEEN ? AND ?",(start,end)):
            match=SEC.fullmatch(source or "")
            if match and match[3]==acc and match[2]==acc.replace("-","") and (not issuer or str(issuer).lstrip("0")==match[1].lstrip("0")):
                yield match[1].lstrip("0"),acc,day
    live=path.with_name("insider_live.sqlite3")
    if live.is_file():
        with closing(connection(live,readonly=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='reports'").fetchone():
                yield from (tuple(r) for r in db.execute("SELECT cik,accession,filed FROM reports WHERE filed BETWEEN ? AND ?",(start,end)))


def financial_rows(data,start,end):
    for path in (data/"sec_companyfacts").glob("*.csv.gz"):
        cik=path.name.split(".",1)[0]
        if not cik.isdecimal():continue
        facts=set()
        with gzip.open(path,"rt",encoding="utf-8-sig",newline="") as handle:
            for r in csv.DictReader(handle):
                if start<=r["filed"]<=end and r["value"] not in ("",None):
                    facts.add((r["filed"],r["source"]))
        for day,source in facts:
            match=SEC.fullmatch(source or "")
            if match and match[1].lstrip("0")==cik and match[2]==match[3].replace("-",""):
                yield cik,match[3],day


def refresh(db,data):
    start,end=bounds()
    sources=[("ownership",data/"insider_activity.sqlite3"),("financials",data/"sec_companyfacts"/"coverage.csv")]
    db.execute("CREATE TEMP TABLE IF NOT EXISTS receipt_batch(issuer TEXT,accession TEXT,filed TEXT,PRIMARY KEY(issuer,accession)) WITHOUT ROWID")
    for category,path in sources:
        if not path.is_file():continue
        key="receipts_"+category
        live=data/"insider_live.sqlite3"
        stamp=str((path.stat().st_mtime_ns,live.stat().st_mtime_ns if category=="ownership" and live.is_file() else 0,start,end))
        previous=db.execute("SELECT value FROM progress WHERE key=?",(key,)).fetchone()
        if previous and previous["value"]==stamp:continue
        with db:
            db.execute("DELETE FROM receipt_batch")
            rows=ownership_rows(path,start,end) if category=="ownership" else financial_rows(data,start,end)
            db.executemany("INSERT OR IGNORE INTO receipt_batch VALUES (?,?,?)",rows)
        # Resolving the subject CIK matters for companies that file as owners of another issuer.
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM receipts WHERE category=?",(category,))
            db.execute("""INSERT INTO receipts SELECT b.issuer,b.accession,?,b.filed FROM receipt_batch b
                CROSS JOIN filings f ON f.issuer=b.issuer AND f.accession=b.accession AND f.filed=b.filed
                WHERE EXISTS(SELECT 1 FROM issuers i WHERE i.issuer=b.issuer)""",(category,))
            print("structured",category,db.execute("SELECT changes()").fetchone()[0],flush=True)
            db.execute("INSERT OR REPLACE INTO progress VALUES(?,?)",(key,stamp))


if __name__=="__main__":
    data=ROOT/"data"
    with closing(connection(data/NAME)) as db:
        initialize(db)
        refresh(db,data)
        publish_totals(db)
