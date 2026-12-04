"""Public read model for the rolling three-year regulatory filing inventory."""
from contextlib import closing
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
import csv
import json
import sqlite3
from zoneinfo import ZoneInfo


def bounds(asof=None):
    end = asof or datetime.now(ZoneInfo("America/New_York")).date()
    if isinstance(end, str):
        end = date.fromisoformat(end)
    try:
        start = end.replace(year=end.year - 3)
    except ValueError:
        start = end.replace(year=end.year - 3, day=28)
    return start.isoformat(), end.isoformat()


NAME = "filing_window.sqlite3"
COUNTS = """COUNT(*) AS listed, COALESCE(SUM(body),0) AS bodies_reviewed,
    COALESCE(SUM(exhibits),0) AS exhibits_listed, COALESCE(SUM(extracted),0) AS exhibits_reviewed,
    COALESCE(SUM(manifest AND body AND exhibits=extracted),0) AS filings_reviewed,
    COALESCE(SUM(manifest),0) AS manifests_reviewed, COALESCE(SUM(error!=''),0) AS retry_filings"""


@lru_cache(maxsize=4)
def _issuer_symbols(path,mtime):
    with path.open(encoding="utf-8-sig",newline="") as source:
        return {r["ticker"].upper().replace("-",".").replace("/","."):r["cik"] or r["ticker"]
                for r in csv.DictReader(source)}


def _issuer_key(data_dir,value):
    key=str(value or "").strip().upper()
    if key.isdecimal():
        return key.lstrip("0") or "0"
    path=Path(data_dir)/"universe.csv"
    if path.is_file():
        return _issuer_symbols(path,path.stat().st_mtime_ns).get(key.replace("-",".").replace("/","."),key)
    return key


def connection(path, *, readonly=False):
    db = sqlite3.connect(path.resolve().as_uri() + ("?mode=ro" if readonly else ""),
                         uri=True, timeout=20)
    db.row_factory = sqlite3.Row
    return db


def initialize(db):
    db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS issuers(issuer TEXT PRIMARY KEY,ticker TEXT,status TEXT,
            observed_through TEXT,source TEXT,note TEXT,stamp TEXT);
        CREATE TABLE IF NOT EXISTS filings(issuer TEXT,accession TEXT,filed TEXT,form TEXT,period TEXT,
            url TEXT,priority INTEGER,body INTEGER DEFAULT 0,manifest INTEGER DEFAULT 0,
            exhibits INTEGER DEFAULT 0,extracted INTEGER DEFAULT 0,analysis INTEGER DEFAULT 0,
            error TEXT DEFAULT '',retry_after INTEGER DEFAULT 0,PRIMARY KEY(issuer,accession)) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS filing_dates ON filings(issuer,filed DESC);
        CREATE INDEX IF NOT EXISTS filing_queue ON filings(filed DESC,priority,accession DESC)
            WHERE manifest=0 OR body=0 OR exhibits!=extracted;
        CREATE TABLE IF NOT EXISTS exhibits(issuer TEXT,accession TEXT,url TEXT,label TEXT,reviewed INTEGER,
            PRIMARY KEY(issuer,accession,url)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS excerpts(issuer TEXT,accession TEXT,topic TEXT,url TEXT,locator TEXT,
            quote TEXT,PRIMARY KEY(issuer,accession,topic,url,locator)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS progress(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE IF NOT EXISTS regulator_financials(issuer TEXT,period TEXT,source TEXT,fields TEXT,
            PRIMARY KEY(issuer,period)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS terms(issuer TEXT,accession TEXT,topic TEXT,field TEXT,url TEXT,locator TEXT,
            label TEXT,value TEXT,quote TEXT,PRIMARY KEY(issuer,accession,field,url,locator,value)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS receipts(issuer TEXT,accession TEXT,category TEXT,filed TEXT,
            PRIMARY KEY(issuer,accession,category)) WITHOUT ROWID;
    """)


def _filing_rows(db,key,start,end,limit,offset):
    filings=[dict(row) for row in db.execute("""SELECT accession,form,filed,period,url,
        body,manifest,exhibits,extracted,error FROM filings WHERE issuer=? AND filed BETWEEN ? AND ?
        ORDER BY filed DESC,priority,accession DESC LIMIT ? OFFSET ?""",(key,start,end,limit,offset))]
    structured=_has_receipts(db)
    for filing in filings:
        acc=filing["accession"]
        filing["index_url"]=(filing["url"].rsplit("/",1)[0]+"/"+acc+"-index.htm"
                             if not acc.startswith("FDIC-") else filing["url"])
        filing["attachments"]=[dict(r) for r in db.execute("""SELECT url,label,reviewed FROM exhibits
            WHERE issuer=? AND accession=? ORDER BY label,url""",(key,acc))]
        filing["structured_sources"]=[r[0] for r in db.execute(
            "SELECT category FROM receipts WHERE issuer=? AND accession=?",(key,acc))] if structured else []
    return filings


def company_filings(data_dir,cik_or_ticker,offset=0,limit=50,asof=None):
    start,end=bounds(asof)
    key=_issuer_key(data_dir,cik_or_ticker)
    limit=max(1,min(int(limit),200))
    offset=max(0,int(offset))
    result=dict(start=start,end=end,offset=offset,limit=limit,total=0,rows=[])
    path=Path(data_dir)/NAME
    if path.is_file():
        with closing(connection(path,readonly=True)) as db:
            result["total"]=db.execute("SELECT COUNT(*) FROM filings WHERE issuer=? AND filed BETWEEN ? AND ?",
                                       (key,start,end)).fetchone()[0]
            result["rows"]=_filing_rows(db,key,start,end,limit,offset)
    return result


def company_window(data_dir, cik_or_ticker, limit=12, asof=None):
    start, end = bounds(asof)
    key = _issuer_key(data_dir,cik_or_ticker)
    result = dict(start=start, end=end, inventory_status="pending", observed_through="",
                  source="", note="", listed=0, bodies_reviewed=0, exhibits_listed=0,
                  exhibits_reviewed=0, filings_reviewed=0, manifests_reviewed=0, retry_filings=0,
                  structured_ownership=0,structured_financials=0,evidence=[], terms=[], filings=[])
    path = Path(data_dir) / NAME
    if not path.is_file():
        return result
    with closing(connection(path, readonly=True)) as db:
        meta = db.execute("SELECT * FROM issuers WHERE issuer=?", (key,)).fetchone()
        if not meta:
            return result
        result.update(inventory_status=meta["status"], observed_through=meta["observed_through"],
                      source=meta["source"], note=meta["note"])
        if meta["status"]=="regulator":
            result["regulator_disclosure_source"]="https://efr.fdic.gov/fcxweb/efr/index.html"
            if key.isdigit():
                result["sec_source"]="https://data.sec.gov/submissions/CIK"+key.zfill(10)+".json"
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='regulator_financials'").fetchone():
                result["regulator_financials"]=[dict(period=r["period"],source=r["source"],fields=json.loads(r["fields"]))
                    for r in db.execute("SELECT * FROM regulator_financials WHERE issuer=? AND period BETWEEN ? AND ? ORDER BY period DESC",
                                        (key,start,end))]
        result.update(db.execute("SELECT "+COUNTS+" FROM filings WHERE issuer=? AND filed BETWEEN ? AND ?",
                                 (key,start,end)).fetchone())
        if _has_receipts(db):
            for category,n in db.execute("SELECT category,COUNT(*) FROM receipts WHERE issuer=? AND filed BETWEEN ? AND ? GROUP BY category",
                                         (key,start,end)):
                result["structured_"+category]=n
        if limit > 0:
            result["filings"] = _filing_rows(db,key,start,end,limit,0)
            # Limit each topic separately so a dense financing document cannot hide contracts or facilities.
            rows = db.execute("""SELECT topic,source,quote,locator,filed,form FROM (
                SELECT e.topic,e.url source,e.quote,e.locator,f.filed,f.form,
                       row_number() OVER(PARTITION BY e.topic ORDER BY f.filed DESC,e.accession DESC,e.locator) rank
                  FROM excerpts e JOIN filings f USING(issuer,accession)
                  WHERE e.issuer=? AND f.filed BETWEEN ? AND ?)
                WHERE rank<=? ORDER BY rank,filed DESC,topic LIMIT ?""",(key,start,end,limit,limit))
            result["evidence"] = [dict(row) for row in rows]
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='terms'").fetchone():
                result["terms"] = [dict(row) for row in db.execute("""SELECT topic,field,label,value,source,quote,locator,filed,form
                    FROM (SELECT t.topic,t.field,t.label,t.value,t.url source,t.quote,t.locator,f.filed,f.form,
                          row_number() OVER(PARTITION BY t.topic,t.field ORDER BY f.filed DESC,t.accession DESC,t.locator) rank
                          FROM terms t JOIN filings f USING(issuer,accession) WHERE t.issuer=? AND f.filed BETWEEN ? AND ?)
                    WHERE rank<=? ORDER BY rank,filed DESC,(field='outstanding_balance') DESC,topic,field LIMIT ?""",(key,start,end,limit,limit*4))]
    return result


def _has_receipts(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='receipts'").fetchone() is not None


def _totals(db, start, end):
    result = dict(start=start, end=end, issuers=0, indexed=0, partial=0, regulator=0, pending=0,
                  listed=0,bodies_reviewed=0,exhibits_listed=0,exhibits_reviewed=0,
                  filings_reviewed=0,manifests_reviewed=0,retry_filings=0,
                  structured_ownership=0,structured_financials=0)
    if db is not None:
        for status, n in db.execute("SELECT status,COUNT(*) FROM issuers GROUP BY status"):
            result[status] = n
            result["issuers"] += n
        # Reading the register in primary-key order avoids random seeks across a million rows.
        result.update(db.execute("SELECT "+COUNTS+" FROM filings f INDEXED BY sqlite_autoindex_filings_1 "
                                 "WHERE filed BETWEEN ? AND ? AND EXISTS(SELECT 1 FROM issuers i WHERE i.issuer=f.issuer)",
                                 (start,end)).fetchone())
        if _has_receipts(db):
            for category,n in db.execute("""SELECT category,COUNT(*) FROM receipts s WHERE s.filed BETWEEN ? AND ?
                AND EXISTS(SELECT 1 FROM issuers i WHERE i.issuer=s.issuer) GROUP BY category""",(start,end)):
                result["structured_"+category]=n
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='feed_days'").fetchone():
            for state,n in db.execute("SELECT status,COUNT(*) FROM feed_days WHERE day BETWEEN ? AND ? GROUP BY status",(start,end)):
                result["bulk_days_"+state]=n
    return result


def publish_totals(db):
    start,end=bounds()
    value=_totals(db,start,end)
    value["updated"]=datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="seconds")
    with db:
        db.execute("INSERT OR REPLACE INTO progress VALUES('totals',?)",(json.dumps(value),))


def window_totals(data_dir, asof=None):
    start,end=bounds(asof)
    path=Path(data_dir)/NAME
    if not path.is_file():
        return _totals(None,start,end)
    with closing(connection(path,readonly=True)) as db:
        saved=db.execute("SELECT value FROM progress WHERE key='totals'").fetchone()
        if saved:
            saved=json.loads(saved["value"])
            if saved["start"]==start and saved["end"]==end:
                return saved
        return _totals(db,start,end)
