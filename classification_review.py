"""Issuer-level research status and point-in-time history of source-backed role changes."""
import json
import sqlite3
import time
from collections import defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path

import industry_roles
from filing_window import bounds

LABELS={"verified":"세부 사업 확인","reviewed_unresolved":"원문 검토 · 판정 보류","source_unavailable":"사업 근거 확보 대기"}
FIELDS="ticker name cik state label reason documents followups_indexed followups_checked date source review_excerpt excerpt_source excerpt_date".split()
REVIEWS=("operating_review.csv","issuer_product_passages.csv","software_review.csv","healthcare_review.csv","shell_review.csv","mineral_review_notes.csv")


@lru_cache(maxsize=4)
def _notes(paths):
    from market_data import _csv
    result=defaultdict(dict)
    for path,_ in paths:
        excerpt_issuers=set()
        for r in _csv(path):
            key=r["cik"] or r["ticker"]
            if path.name=="operating_review.csv":
                result[key].update(r)
            elif path.name=="issuer_product_passages.csv":
                if key not in excerpt_issuers:
                    result[key].update(review_excerpt=r["quote"],excerpt_source=r["source"],excerpt_date=r["date"])
                    excerpt_issuers.add(key)
            elif path.name in {"shell_review.csv","mineral_review_notes.csv"}:
                quote=r.get("quote") or r.get("event_quote") or r.get("identity_quote")
                if quote and r.get("source") and result[key].get("state")!="verified":
                    result[key].update(state="reviewed_unresolved",reason=r["reason"],date=r["date"],source=r["source"])
                    if quote:
                        result[key].update(review_excerpt=quote,excerpt_source=r.get("event_source") or r["source"],excerpt_date=r.get("event_date") or r["date"])
            elif r.get("source") and (r["state"]=="verified" or result[key].get("state")!="verified" and r["state"]=="reviewed_unresolved"):
                result[key].update({k:r[k] for k in ("state","reason","date","source") if r.get(k)})
    return result


def notes(data):
    paths=[data/name for name in REVIEWS]
    inputs=tuple((p,p.stat().st_mtime_ns) for p in paths if p.is_file())
    db_path=data/"filing_research.sqlite3"
    if not db_path.is_file():return _notes(inputs)
    return _current_notes(inputs,db_path,bounds(),int(time.monotonic()//120))


@lru_cache(maxsize=3)
def _current_notes(inputs,path,window,bucket):
    result={k:r.copy() for k,r in _notes(inputs).items()}
    waiting=[c for c,r in result.items() if r.get("state")=="source_unavailable" and c.isdigit()]
    if not waiting:return result
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=15)
    try:
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE name IN ('filings','filing_evidence')")}
        if not {"filings","filing_evidence"}<=tables:return result
        where="f.cik IN (SELECT value FROM json_each(?)) AND f.status='reviewed' AND f.filed BETWEEN ? AND ?"
        args=(json.dumps(waiting),*window)
        descriptions={}
        for c,url,day,quote in db.execute("SELECT f.cik,e.source_url,f.filed,e.quote FROM filings f JOIN filing_evidence e USING(accession) WHERE "+
                where+" AND e.category='business_description' AND length(e.quote)>=45 ORDER BY f.filed DESC,length(e.quote) DESC",args):
            descriptions.setdefault(c,(url,day,quote))
        documents=defaultdict(list)
        for c,url,day,form in db.execute("SELECT f.cik,f.url,f.filed,f.form FROM filings f WHERE "+where+" ORDER BY f.filed DESC,f.accession DESC",args):
            documents[c].append((url,day,form))
        for c,docs in documents.items():
            n=result[c]; n["documents"]=len(docs)
            annual=next((r for r in docs if r[2].removesuffix("/A") in {"10-K","20-F","40-F","S-1","F-1","424B4"}),None)
            if c in descriptions:
                url,day,quote=descriptions[c]
                n.update(state="reviewed_unresolved",source=url,date=day,review_excerpt=quote,excerpt_source=url,excerpt_date=day,
                         reason="공시의 사업 설명을 확인했으며 세부 제품·영업 역할 판정 근거가 부족합니다.")
            elif annual:
                n.update(state="reviewed_unresolved",source=annual[0],date=annual[1],reason="연차·등록 공시를 검토했으며 세부 제품·영업 역할을 특정할 원문 근거가 부족합니다.")
            else:
                n.update(source=docs[0][0],date=docs[0][1],reason=f"공시 {len(docs)}건을 수집했으며 직접 사업 설명이 담긴 원문을 기다립니다.")
        return result
    finally:db.close()


def business_changes(data,cik):
    from industry_analysis import csv_rows
    rows=[r for filename in ("operating_exits.csv","compute_business_changes.csv") for r in csv_rows(data/filename) if r["cik"]==cik]
    for r in csv_rows(data/"mineral_review_notes.csv"):
        if r["cik"]==cik and "spun-off" in r["quote"].lower():
            rows.append(dict(r,code="",detail=r["reason"]))
    events={"combination_completed":"합병 종결","combination_agreed":"합병 본계약 체결","letter_of_intent":"인수 의향서 체결",
            "agreement_terminated_review":"합병 계약 종료","liquidation":"청산·전체 환매 결정"}
    for r in csv_rows(data/"shell_review.csv"):
        if r["cik"]==cik and r["status"] in events and r["event_quote"] and r["event_source"]:
            rows.append(dict(cik=cik,ticker=r["ticker"],code="",date=r["event_date"],source=r["event_source"],
                             quote=r["event_quote"],detail=events[r["status"]],stage="사업 결합·청산"))
    return sorted(rows,key=lambda r:r["date"],reverse=True)


def status(company,proof,note=None):
    note=note or {}
    if proof:
        state="verified";why="세부 제품·사업과 발행사를 연결하는 공시 또는 기관 자료를 확인했습니다."
    elif note.get("state") in ("verified","reviewed_unresolved"):
        state="reviewed_unresolved";why=note.get("reason") or "확보한 공시를 검토했으며 세부 사업 판정 근거가 부족합니다."
    else:
        state="source_unavailable";why=note.get("reason") or ("발행사 사업 원문 확보 대기" if company.get("cik") else "발행사 식별번호와 공식 사업자료 확인 대기")
    source=(proof or {}).get("source") or note.get("source","")
    return {**{k:company.get(k,"") for k in ("ticker","name","cik")},**{k:note.get(k) for k in ("documents","followups_checked","followups_indexed","review_excerpt","excerpt_source","excerpt_date")},
            "state":state,"label":LABELS[state],"reason":why,"date":(proof or {}).get("date") or note.get("date",""),"source":source}


def ledger(data):
    db=sqlite3.connect(data/"industry_role_history.sqlite3",timeout=30)
    db.row_factory=sqlite3.Row
    db.executescript("""PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS snapshots(file TEXT, cik TEXT, identity TEXT, record TEXT, observed TEXT, retired TEXT,
          PRIMARY KEY(file,cik,identity,observed));
        CREATE INDEX IF NOT EXISTS snapshots_issuer ON snapshots(cik,retired);
        CREATE TABLE IF NOT EXISTS inputs(file TEXT PRIMARY KEY, stamp TEXT);""")
    return db


def record_history(data):
    today=date.today().isoformat()
    with ledger(data) as db:
        db.execute("BEGIN IMMEDIATE")
        for path,stamp in industry_roles.role_files(data):
            last=db.execute("SELECT stamp FROM inputs WHERE file=?",(path.name,)).fetchone()
            if last and last[0]==str(stamp):continue
            rows=industry_roles._read(((path,stamp),))
            saved={(r["cik"],r["identity"]):r["record"] for r in db.execute("SELECT * FROM snapshots WHERE file=? AND retired IS NULL",(path.name,))}
            current={}
            for cik,roles in rows.items():
                for r in roles:
                    identity=json.dumps([r["code"],r["stage"],r["source"],r["quote"]],ensure_ascii=False)
                    current[cik,identity]=json.dumps(r,ensure_ascii=False)
            for cik,identity in saved.keys()-current.keys():
                db.execute("UPDATE snapshots SET retired=? WHERE file=? AND cik=? AND identity=? AND retired IS NULL",(today,path.name,cik,identity))
            for key,value in current.items():
                if saved.get(key)==value:continue
                db.execute("""INSERT INTO snapshots VALUES(?,?,?,?,?,NULL) ON CONFLICT(file,cik,identity,observed)
                              DO UPDATE SET record=excluded.record,retired=NULL""",(path.name,*key,value,today))
            db.execute("INSERT OR REPLACE INTO inputs VALUES(?,?)",(path.name,str(stamp)))
    db.close()


def history(data,cik,asof=None):
    path=data/"industry_role_history.sqlite3"
    if not path.is_file():return []
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
    try:
        if asof:
            rows=db.execute("""SELECT record,retired FROM snapshots WHERE cik=? AND retired>? AND observed<=?
                               AND json_extract(record,'$.date')<=?""",(cik,asof,asof,asof))
        else:
            rows=db.execute("SELECT record,retired FROM snapshots WHERE cik=? AND retired IS NOT NULL ORDER BY retired DESC LIMIT 12",(cik,))
        return [{**json.loads(r),"retired":when} for r,when in rows]
    finally:db.close()
