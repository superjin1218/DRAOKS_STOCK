"""Reconcile ownership filings into the three-year issuer activity index."""
import argparse
import csv
import hashlib
import itertools
import gzip
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from datetime import date,datetime,timedelta,timezone

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from insider_snapshot import reconcile,window


def checked_period(data,cik,known,through,asof,filing_issuers=None):
    """Advance quarterly coverage only across SEC submissions with a matching ownership source."""
    file=data.parent/".cache/filing-research/submissions"/(cik+".json.gz")
    if not file.is_file():return through,None,None
    try:
        sub=json.loads(gzip.decompress(file.read_bytes()))
        if str(sub["cik"]).lstrip("0")!=cik:return through,None,None
        # The previous US calendar day is fully elapsed even when an inventory was fetched intraday.
        fetched=datetime.fromtimestamp(file.stat().st_mtime,timezone(timedelta(hours=-5))).date()-timedelta(days=1)
        checked=min(asof,fetched.isoformat())
        pages=[sub["filings"]["recent"]]
        if checked<=through:return through,checked,0
        for part in sub["filings"].get("files",[]):
            if part.get("filingTo","")<=through or part.get("filingFrom","")>checked:continue
            filename=part.get("name","")
            if not re.fullmatch(r"CIK\d+-submissions-\d+\.json",filename):return through,checked,None
            archived=data/cik/"filings"/filename
            if not archived.is_file():return through,checked,None
            pages.append(json.loads(archived.read_bytes()))
        missing={}
        for page in pages:
            for form,acc,day in zip(page["form"],page["accessionNumber"],page["filingDate"],strict=True):
                # An issuer can also file as the reporting owner of a different company's securities.
                actual=(filing_issuers or {}).get(acc)
                if through<day<=checked and form in ("4","4/A","5","5/A") and acc not in known and (not actual or cik in actual):
                    missing[acc]=day
        if missing:return (date.fromisoformat(min(missing.values()))-timedelta(days=1)).isoformat(),checked,len(missing)
        return checked,checked,0
    except (OSError,KeyError,TypeError,ValueError):return through,None,None


def build(directory,data):
    import duckdb
    manifest=json.loads((directory/"ownership-manifest.json").read_bytes())
    start,end=window()
    active={r["cik"] for r in csv.DictReader((data/"universe.csv").open(encoding="utf-8-sig")) if r["cik"]}
    query=duckdb.connect()
    for kind in ("insider_filings","insider_transactions"):
        paths=[]
        for entry in manifest["tables"][kind]["manifests"]:
            if not int(start[:4])-1<=entry["year"]<=int(end[:4]):continue
            path=directory/f"{kind}-{entry['year']}.parquet"
            if hashlib.sha256(path.read_bytes()).hexdigest()!=entry["files"][0]["sha256"]:
                raise ValueError(f"소유권 원본 체크섬 불일치 {path}")
            paths.append(str(path))
        query.read_parquet(paths,union_by_name=True).create_view(kind)
    quarter=query.execute("""SELECT max(regexp_extract(rawArchiveKey,'datasets/([0-9]{4}q[1-4])/',1))
                             FROM insider_filings WHERE rawArchiveKey LIKE '%/datasets/%'""").fetchone()[0]
    through=quarter[:4]+("-03-31","-06-30","-09-30","-12-31")[int(quarter[-1])-1]
    filing_issuers=dict(query.execute("""SELECT accession,list(distinct ltrim(issuerCik,'0')) from insider_filings
        where filingDate>? and issuerCik is not null and ltrim(issuerCik,'0')!='' group by accession""",[through]).fetchall())
    last=str(query.execute("SELECT max(filingDate) FROM insider_filings").fetchone()[0])
    query.execute("CREATE TEMP TABLE roster(cik VARCHAR)")
    query.executemany("INSERT INTO roster VALUES (?)",[(c,) for c in active])
    query.execute("""CREATE TEMP TABLE forms AS SELECT ltrim(issuerCik,'0') cik,accession,formType,
        max(filingDate)::VARCHAR filed, max(dateOfOriginalSubmission)::VARCHAR original,
        string_agg(DISTINCT ownerCik,',' ORDER BY ownerCik) ids,string_agg(DISTINCT ownerName,', ' ORDER BY ownerName) owners,
        string_agg(DISTINCT concat_ws(' · ',nullif(officerTitle,''),case when isDirector then 'Director' end,
            case when isOfficer and coalesce(officerTitle,'')='' then 'Officer' end,
            case when isTenPercentOwner then '10% owner' end,case when isOther then 'Other' end),', ') role, bool_or(aff10b5One) plan
        FROM insider_filings JOIN roster ON ltrim(issuerCik,'0')=roster.cik
        WHERE formType IN ('4','4/A','5','5/A') AND filingDate<=? GROUP BY 1,2,3""",[end])
    cursor=query.execute("""SELECT f.*,t.transactionDate::VARCHAR,t.transactionCode,t.rowKind,t.securityTitle,t.shares,
        t.pricePerShare,t.directIndirect,t.acquiredDisposed,t.natureOfOwnership,t.underlyingTitle
        FROM forms f LEFT JOIN insider_transactions t ON f.accession=t.accession AND f.cik=ltrim(t.issuerCik,'0')
        AND t.transactionCode IS NOT NULL AND t.transactionDate IS NOT NULL ORDER BY f.cik,f.filed,f.accession,t.rowSk""")
    def stream():
        while batch:=cursor.fetchmany(10000):
            yield from batch
    target=data/"insider_activity.sqlite3"
    with tempfile.NamedTemporaryFile(dir=data,prefix="insider_activity.",suffix=".building",delete=False) as pending_file:
        tmp=Path(pending_file.name)
    with sqlite3.connect(tmp) as db:
        db.executescript("""CREATE TABLE forms(accession TEXT PRIMARY KEY,filed TEXT,owner TEXT,role TEXT,form TEXT,plan INTEGER,source TEXT,issuer TEXT);
            CREATE TABLE trades(cik TEXT,accession TEXT,date TEXT,code TEXT,kind TEXT,security TEXT,shares REAL,price REAL,amount REAL,direct_indirect TEXT,review_state TEXT,acquired_disposed TEXT,ownership_nature TEXT,underlying TEXT);
            CREATE TABLE coverage(cik TEXT PRIMARY KEY,through TEXT,last_filing TEXT,pending INTEGER,registry_checked TEXT,missing_forms INTEGER,has_ownership_forms INTEGER);""")
        db.executemany("INSERT INTO coverage VALUES (?,?,?,0,NULL,NULL,0)",((c,through,last) for c in active))
        seen=set()
        columns="accession date code kind security shares price amount direct_indirect review_state acquired_disposed ownership_nature underlying".split()
        for cik,group in itertools.groupby(stream(),key=lambda x:x[0]):
            seen.add(cik)
            reports=[]
            forms=[]
            for accession,filing in itertools.groupby(group,key=lambda x:x[1]):
                rows=[]
                for _,_,form,filed,original,ids,owner,role,plan,day,code,kind,security,shares,price,direct,ad,nature,underlying in filing:
                    if day and code:
                        rows.append(dict(accession=accession,date=day,filed=filed,code=code,kind=kind,security=security,
                                    shares=shares,price=price,amount=shares*price if price is not None and shares is not None else None,
                                    direct_indirect=direct,acquired_disposed=ad,ownership_nature=nature,underlying=underlying))
                reports.append(dict(accession=accession,form=form,filed=filed,original=original or "",owner_ids=(ids or "").split(","),rows=rows))
                forms.append((accession,filed,owner,role,form,plan,f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-','')}/{accession}-index.htm"))
            rows,pending=reconcile(reports,start)
            recent=[r for r in rows if start<=r["filed"]<=end and r["date"]<=end]
            needed={r["accession"] for r in recent} | {f[0] for f in forms if start<=f[1]<=end}
            db.executemany("INSERT INTO forms VALUES (?,?,?,?,?,?,?,?)",((*f,cik) for f in forms if f[0] in needed))
            db.executemany("INSERT INTO trades VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",((cik,*(r[k] for k in columns)) for r in recent))
            checked,registry,missing=checked_period(data,cik,{f[0] for f in forms},through,end,filing_issuers)
            db.execute("UPDATE coverage SET through=?,pending=?,registry_checked=?,missing_forms=?,has_ownership_forms=? WHERE cik=?",(checked,pending,registry,missing,int(bool(needed)),cik))
        for cik in active-seen:
            checked,registry,missing=checked_period(data,cik,set(),through,end,filing_issuers)
            db.execute("UPDATE coverage SET through=?,registry_checked=?,missing_forms=? WHERE cik=?",(checked,registry,missing,cik))
        db.execute("CREATE INDEX trades_issuer_date ON trades(cik,date DESC)")
        db.execute("CREATE INDEX forms_issuer_date ON forms(issuer,filed)")
        print("ownership",db.execute("SELECT count(*) FROM trades").fetchone()[0],"transactions;",len(active),"issuers;",through,last,flush=True)
    db.close()
    query.close()
    for attempt in range(20):
        try:
            os.replace(tmp,target)
            break
        except PermissionError:
            if attempt==19:raise
            time.sleep(.25)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--directory",type=Path,default=ROOT/".cache/us-equities/ownership")
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    args=parser.parse_args()
    build(args.directory,args.data)
