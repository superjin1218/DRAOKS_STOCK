"""Persistent on-demand DRAKOS flow runs, with separately recoverable market and AI results."""
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from fastapi import HTTPException

import codex_bridge
import flow_market as market
import flow_picks
import flow_sources as sources

LOG = logging.getLogger(__name__)


def encode(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def top_sectors(rows):
    eligible=[r for r in rows if r["code"]!=market.UNKNOWN and r["included"] and r["pct"] is not None]
    ranked=[sorted(eligible,key=lambda r:(-r[field],r["code"]))[:20] for field in ("pct","delta")]
    return list(dict.fromkeys(r["code"] for pair in zip(*ranked) for r in pair))


def inventory(folder, names=None):
    files={}
    try:
        with os.scandir(folder) as entries:
            for e in entries:
                if names is not None and e.name not in names:
                    continue
                if names is None and not e.name.endswith((".csv",".json")):
                    continue
                try:
                    st=e.stat()
                except FileNotFoundError:
                    continue
                files[e.name]=(st.st_mtime_ns,st.st_size)
    except FileNotFoundError:
        pass
    return files


def file_stamp(path):
    try:
        st=path.stat()
        return (st.st_mtime_ns,st.st_size)
    except FileNotFoundError:
        return None


class FlowRuns:
    def __init__(self,data,runtime,catalog_db,request_price=None):
        self.data,self.root,self.catalog_db=data,runtime/"flows",catalog_db
        self.request_price=request_price
        self.stop=threading.Event()
        self.wake=threading.Event()
        self.worker=None
        self.refresh_pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix="flow-prices")
        self.refresh_lock=threading.Lock()
        self.refreshes={}
        self.refresh_errors={}

    def connect(self):
        db=sqlite3.connect(self.root/"runs.sqlite3",timeout=15)
        db.row_factory=sqlite3.Row
        return db

    def initialize(self):
        self.root.mkdir(parents=True,exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, created TEXT, priority TEXT, feed TEXT,
                    state TEXT, stage TEXT, target INTEGER DEFAULT 0, examined INTEGER DEFAULT 0, collected INTEGER DEFAULT 0,
                    warning TEXT DEFAULT '', error TEXT DEFAULT '');
                CREATE TABLE IF NOT EXISTS periods(run TEXT,period TEXT,window TEXT,source TEXT,banner TEXT,
                    PRIMARY KEY(run,period));
                CREATE TABLE IF NOT EXISTS sectors(run TEXT,period TEXT,code TEXT,signature TEXT,summary TEXT,
                    detail TEXT,picks TEXT,issue TEXT DEFAULT '',PRIMARY KEY(run,period,code));
                CREATE TABLE IF NOT EXISTS flow_work(run TEXT,period TEXT,code TEXT,state TEXT,requested REAL,
                    PRIMARY KEY(run,period,code));
                CREATE TABLE IF NOT EXISTS flow_decisions(key TEXT PRIMARY KEY,picks TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS flow_daily(ticker TEXT PRIMARY KEY,stamp TEXT,first_day TEXT,bars BLOB);
                CREATE TABLE IF NOT EXISTS flow_latest(period TEXT PRIMARY KEY,run TEXT,inputs TEXT);
            """)
            db.execute("BEGIN IMMEDIATE")
            columns={r["name"] for r in db.execute("PRAGMA table_info(runs)")}
            for name,definition in (("model","TEXT"),("auto_started","INTEGER DEFAULT 0"),("banner_pending","INTEGER DEFAULT 0"),("grouping","TEXT")):
                if name not in columns:
                    db.execute(f"ALTER TABLE runs ADD COLUMN {name} {definition}")
            db.execute("UPDATE runs SET state='cancelled',stage='구버전 수급 분석 중단' WHERE model IS NULL AND state IN ('queued','running')")
            db.execute("DELETE FROM flow_work WHERE run IN (SELECT id FROM runs WHERE model IS NULL)")

    def start(self):
        self.worker=threading.Thread(target=self._worker,daemon=True,name="drakos-sector-flow")
        self.worker.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        self.refresh_pool.shutdown(wait=False,cancel_futures=True)
        if self.worker:
            self.worker.join(timeout=3)

    def latest(self,period):
        # Runs built with another sector-grouping rule are never shown; the next refresh replaces them.
        version=market.grouping_version()
        with closing(self.connect()) as db:
            row=db.execute("""SELECT l.run FROM flow_latest l JOIN runs r ON r.id=l.run
                              WHERE l.period=? AND r.grouping=?""",(period,version)).fetchone()
            if not row:
                row=db.execute("""SELECT p.run FROM periods p JOIN runs r ON r.id=p.run
                                  WHERE p.period=? AND r.grouping=? ORDER BY r.created DESC LIMIT 1""",(period,version)).fetchone()
        with self.refresh_lock:
            future=self.refreshes.get(period)
            return dict(id=row[0] if row else None,refreshing=bool(future and not future.done()),
                        refresh_error=self.refresh_errors.get(period,""),sip=all(sources.credentials()))

    def refresh(self,period):
        # Publish existing numeric rankings immediately while new quotes are collected.
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM flow_latest WHERE period=?",(period,)).fetchone():
                old=db.execute("""SELECT r.*,p.window,p.source FROM periods p JOIN runs r ON r.id=p.run
                    WHERE p.period=? AND r.model IS NULL ORDER BY r.created DESC LIMIT 1""",(period,)).fetchone()
                if old:
                    rid=digest([old["id"],period,flow_picks.MODEL,"saved-ranks"])[:32]
                    db.execute("""INSERT OR IGNORE INTO runs(id,created,priority,feed,state,stage,target,examined,collected,model,grouping)
                        VALUES(?,?,?,?,'ready','저장 순위',?,?,?,?,?)""",
                        (rid,old["created"],period,old["source"],old["target"],old["examined"],old["collected"],flow_picks.MODEL,
                         market.grouping_version()))
                    db.execute("INSERT OR IGNORE INTO periods VALUES(?,?,?,?,NULL)",(rid,period,old["window"],old["source"]))
                    db.execute("""INSERT OR IGNORE INTO sectors(run,period,code,signature,summary,detail)
                        SELECT ?,period,code,signature,summary,detail FROM sectors WHERE run=? AND period=?""",(rid,old["id"],period))
                    db.execute("INSERT INTO flow_latest VALUES(?,?,NULL)",(period,rid))
        with self.refresh_lock:
            future=self.refreshes.get(period)
            if not future or future.done():
                self.refresh_errors.pop(period,None)
                self.refreshes[period]=self.refresh_pool.submit(self._refresh,period)
        return self.latest(period)

    def _refresh(self,period):
        try:
            self.build_market(period,datetime.now(timezone.utc))
        except InterruptedError:
            return
        except Exception as exc:
            LOG.exception("Flow ranking refresh %s",period)
            with self.refresh_lock:
                self.refresh_errors[period]="순위 갱신 지연 · "+str(exc)[:200]

    def build_market(self,period,now):
        feed="SIP" if all(sources.credentials()) else "Yahoo"
        window=market.windows(now,feed=="SIP")[period]
        roster=market.nasdaq(self.data)
        if not roster:
            raise ValueError("나스닥 종목 목록을 확인할 수 없습니다.")
        roles=[(p.name,stamp) for p,stamp in market.industry_roles.active_files(self.data)]
        industry_inputs=[roles,file_stamp(self.data/"disclosed_segments.csv"),file_stamp(self.data/"codex_reviewed_taxonomy.csv")]
        price_inputs=[]
        evidence_inputs=[]
        prices=inventory(self.data/"prices") if feed=="Yahoo" else {}
        consensus=inventory(self.data/"consensus")
        issuer_files=("segments.csv","metadata.json","facts.csv","insider_filings.json","guidance.json")
        for row in roster:
            if self.stop.is_set():
                raise InterruptedError()
            ticker,cik=row["ticker"],row["cik"]
            files=inventory(self.data/cik,issuer_files) if cik else {}
            price_inputs.append([prices.get(ticker+".csv"),prices.get(ticker+".json")] if feed=="Yahoo" else None)
            industry_inputs.append((ticker,cik,row["name"],files.get("segments.csv"),files.get("metadata.json")))
            evidence_inputs.append([files.get(f) for f in issuer_files[2:]]+[consensus.get(ticker+".json")])
        industry_key=digest([window["cutoff"][:10],industry_inputs,market.grouping_version()])
        evidence_key=digest([evidence_inputs,roles,file_stamp(self.data/"guidance_verified.json"),
                             file_stamp(self.data/"indicator_history.sqlite3"),file_stamp(self.data/"indicator_history.sqlite3-wal")])
        version=digest([flow_picks.MODEL,flow_picks.SKILL.read_text(encoding="utf8")])
        inputs=digest([window,feed,industry_key,price_inputs,evidence_key,version])
        with closing(self.connect()) as db:
            prior=db.execute("SELECT run FROM flow_latest WHERE period=? AND inputs=?",(period,inputs)).fetchone()
        if prior:
            return prior[0]
        classpath=self.root/"classification"/(industry_key+".z")
        if classpath.is_file():
            members=sources.read(classpath)
        else:
            members=market.primary_sectors(self.data,self.catalog_db,roster,window["cutoff"][:10])
            sources.save(classpath,members)
        if self.stop.is_set():
            raise InterruptedError()
        if feed=="SIP":
            observations=sources.collect_sip(self.root/"sip-cache",list(members),window,self.stop)
        else:
            with closing(self.connect()) as db:
                observations=sources.daily_observations(db,self.data,roster,price_inputs,window,self.stop,self.request_price)
        groups=market.rank_sectors(members,observations,window)
        if not any(g["included"] for c,g in groups.items() if c!=market.UNKNOWN):
            raise ValueError("선택 기간의 비교 시세 확보 중")
        packed=[]
        for code,g in groups.items():
            summary=encode({k:v for k,v in g.items() if k not in ("members","excluded")})
            detail=encode(dict(members=g["members"],excluded=g["excluded"]))
            packed.append((code,digest([summary,detail]),summary,detail))
        rid=digest([period,window,feed,version,evidence_key,[(r[0],r[1]) for r in packed]])[:32]
        collected=sum(window["current"][-1] in bars for bars in observations.values())
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM runs WHERE id=?",(rid,)).fetchone():
                db.execute("""INSERT INTO runs(id,created,priority,feed,state,stage,target,examined,collected,model,grouping)
                    VALUES(?,?,?,?,'ready','순위 갱신 완료',?,?,?,?,?)""",
                    (rid,now.isoformat(),period,feed,len(roster),len(roster),collected,flow_picks.MODEL,market.grouping_version()))
                db.execute("INSERT INTO periods VALUES(?,?,?,?,NULL)",(rid,period,encode(window),feed))
                db.executemany("INSERT INTO sectors(run,period,code,signature,summary,detail) VALUES(?,?,?,?,?,?)",
                               ((rid,period,*r) for r in packed))
            db.execute("INSERT OR REPLACE INTO flow_latest VALUES(?,?,?)",(period,rid,inputs))
        return rid

    def submit(self,rid,period,code=None):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            run=db.execute("SELECT * FROM runs WHERE id=? AND priority=? AND model=?",(rid,period,flow_picks.MODEL)).fetchone()
            if not run:
                raise ValueError("현재 기간의 순위 갱신 후 시작할 수 있습니다.")
            rows=db.execute("SELECT code,summary,picks FROM sectors WHERE run=? AND period=?",(rid,period)).fetchall()
            pending={r["code"] for r in rows if r["picks"] is None}
            if code is None:
                codes=top_sectors([json.loads(r["summary"]) for r in rows])
                if run["auto_started"] and run["state"] in ("queued","running"):
                    return rid
                db.execute("UPDATE runs SET auto_started=1,banner_pending=1 WHERE id=? AND EXISTS (SELECT 1 FROM periods WHERE run=runs.id AND banner IS NULL)",(rid,))
            else:
                if not any(r["code"]==code and code!=market.UNKNOWN and json.loads(r["summary"])["included"] for r in rows):
                    raise ValueError("선정 가능한 섹터가 없습니다.")
                codes=[code]
            added=False
            for item in codes:
                if item not in pending:
                    continue
                cursor=db.execute("""INSERT INTO flow_work VALUES(?,?,?,'queued',?)
                    ON CONFLICT(run,period,code) DO UPDATE SET state='queued',requested=excluded.requested
                    WHERE flow_work.state='error'""",(rid,period,item,time.time() if code else None))
                added|=bool(cursor.rowcount)
            banner=db.execute("SELECT banner FROM periods WHERE run=? AND period=?",(rid,period)).fetchone()[0]
            if added or (code is None and not banner):
                db.execute("UPDATE runs SET state='queued',stage='Luna 선정 요청',error='' WHERE id=?",(rid,))
        self.wake.set()
        return rid

    def _worker(self):
        with closing(sqlite3.connect(self.root/"worker.sqlite3",timeout=.1)) as leader:
            while not self.stop.is_set():
                try:
                    leader.execute("BEGIN IMMEDIATE")
                    break
                except sqlite3.OperationalError:
                    self.stop.wait(1)
            if self.stop.is_set():
                return
            with closing(self.connect()) as db, db:
                db.execute("UPDATE flow_work SET state='queued' WHERE state='active'")
            while not self.stop.is_set():
                with closing(self.connect()) as db:
                    row=db.execute("""SELECT * FROM runs WHERE state IN ('queued','running') AND model=?
                                      ORDER BY created LIMIT 1""",(flow_picks.MODEL,)).fetchone()
                if not row:
                    self.wake.wait(1)
                    self.wake.clear()
                    continue
                try:
                    self.process(dict(row))
                except InterruptedError:
                    return
                except Exception as exc:
                    LOG.exception("Flow selection %s",row["id"])
                    with closing(self.connect()) as db, db:
                        db.execute("UPDATE flow_work SET state='error' WHERE run=? AND state IN ('queued','active')",(row["id"],))
                        db.execute("UPDATE runs SET state='partial',stage='선정 재시도 가능',error=? WHERE id=?",(str(exc)[:300],row["id"]))

    def process(self,run):
        rid,period=run["id"],run["priority"]
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            window=json.loads(db.execute("SELECT window FROM periods WHERE run=? AND period=?",(rid,period)).fetchone()[0])
            rows=db.execute("""SELECT w.code,s.detail FROM flow_work w JOIN sectors s USING(run,period,code)
                               WHERE w.run=? AND w.period=? AND w.state='queued' AND s.picks IS NULL
                               ORDER BY w.requested DESC,w.rowid""",(rid,period)).fetchall()
            batches=[]
            for r in rows:
                members=json.loads(r["detail"])["members"]
                if not batches or sum(len(v) for v in batches[-1].values())+len(members)>6:
                    if len(batches)==2:
                        break
                    batches.append({})
                batches[-1][r["code"],period]=members
                db.execute("UPDATE flow_work SET state='active' WHERE run=? AND period=? AND code=?",(rid,period,r["code"]))
            db.execute("UPDATE runs SET state='running',stage='Luna 종목 선정 중' WHERE id=?",(rid,))
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs=[pool.submit(self.evaluate,rid,b,window,run["feed"]) for b in batches]
            for job in jobs:
                job.result()
        with closing(self.connect()) as db:
            run=db.execute("SELECT * FROM runs WHERE id=?",(rid,)).fetchone()
            p=db.execute("SELECT banner FROM periods WHERE run=? AND period=?",(rid,period)).fetchone()
            if run["banner_pending"] and not p[0]:
                rows=db.execute("SELECT summary,picks FROM sectors WHERE run=? AND period=?",(rid,period)).fetchall()
                by_code={g["code"]:(g,r["picks"]) for r in rows for g in [json.loads(r["summary"])]}
                targets=top_sectors([g for g,_ in by_code.values()])
                if targets and all(by_code[c][1] for c in targets):
                    winners=[]
                    for c in targets:
                        g,raw=by_code[c]
                        t=json.loads(raw)[0]
                        winners.append(dict(ticker=t["ticker"],name=t["name"],sector=g["name"],sector_reason=t["reason"],
                            evidence={str(i):s for i,s in enumerate(t["sources"])}))
                    banner_key=digest(["banner",flow_picks.MODEL,flow_picks.SKILL.read_text(encoding="utf8"),period,window,winners])
                    hit=db.execute("SELECT picks FROM flow_decisions WHERE key=?",(banner_key,)).fetchone()
                    try:
                        top=json.loads(hit[0]) if hit else flow_picks.select(winners,period,window["cutoff"],1,"자동 상위 섹터 1위 비교",self.stop)[0]
                    except InterruptedError:
                        raise
                    except (OSError,RuntimeError,ValueError) as exc:
                        with db:
                            db.execute("UPDATE runs SET banner_pending=0,error=?,state='partial',stage='배너 선정 재시도 가능' WHERE id=?",
                                       (str(exc)[:250],rid))
                            if db.execute("SELECT 1 FROM flow_work WHERE run=? AND state='queued'",(rid,)).fetchone():
                                db.execute("UPDATE runs SET state='queued' WHERE id=?",(rid,))
                        return
                    top["sector"]=next(w["sector"] for w in winners if w["ticker"]==top["ticker"])
                    with db:
                        db.execute("UPDATE runs SET banner_pending=0 WHERE id=?",(rid,))
                        db.execute("INSERT OR REPLACE INTO flow_decisions VALUES(?,?)",(banner_key,encode(top)))
                        db.execute("UPDATE periods SET banner=? WHERE run=? AND period=?",(encode(top),rid,period))
            with db:
                db.execute("BEGIN IMMEDIATE")
                states={r[0] for r in db.execute("SELECT state FROM flow_work WHERE run=?",(rid,))}
                if not states.intersection(("active","queued")):
                    error="error" in states
                    db.execute("UPDATE runs SET state=?,stage=? WHERE id=?",("partial" if error else "done",
                               "일부 섹터 검증 보류" if error else "요청한 선정 완료",rid))

    def evaluate(self,rid,tasks,window,source):
        cache=self.root/"public-evidence"
        cutoff=window["cutoff"]
        result,keys,prepared={},{},{}
        aliases={}
        version=flow_picks.SKILL.read_text(encoding="utf8")
        def cache_key(key,packets):
            return digest([flow_picks.MODEL,"medium",version,key,window,source,packets])
        issue="선정 근거 검증 실패"
        try:
            pending={}
            with closing(self.connect()) as db:
                for key,rows in tasks.items():
                    pool=flow_picks.sector_packets(self.data,rows,window,source,cache,self.stop)
                    keys[key]=cache_key(key,pool)
                    hit=db.execute("SELECT picks FROM flow_decisions WHERE key=?",(keys[key],)).fetchone()
                    if hit:
                        result[key]=json.loads(hit[0])
                    else:
                        pending[key]=rows
                        prepared.update((p["ticker"],p) for p in pool)
            if pending:
                if len(pending)==1 and len(prepared)>12:
                    key,rows=next(iter(pending.items()))
                    result[key]=flow_picks.select(list(prepared.values()),key[1],cutoff,min(3,len(rows)),rows[0]["sector"],
                                                  self.stop,cache,self.data)
                else:
                    result.update(flow_picks.select_batch(self.data,pending,cutoff,source,cache,self.stop,prepared))
                for key,rows in pending.items():
                    if key in result and any((cache/"verified"/r["ticker"]).is_dir() for r in rows):
                        pool=[prepared[r["ticker"]] for r in rows]
                        flow_picks.enrich(pool,key[1],cutoff,self.stop,cache,self.data,lookup=False)
                        aliases[key]=cache_key(key,pool)
        except InterruptedError:
            raise
        except (RuntimeError,OSError,TypeError,ValueError,KeyError) as exc:
            issue=str(exc)[:280]
        if self.stop.is_set():
            raise InterruptedError()
        with closing(self.connect()) as db, db:
            for code,period in tasks:
                picks=result.get((code,period))
                if picks:
                    value=encode(picks)
                    db.execute("INSERT OR REPLACE INTO flow_decisions VALUES(?,?)",(keys[code,period],value))
                    alias=aliases.get((code,period))
                    if alias and alias!=keys[code,period]:
                        db.execute("INSERT OR REPLACE INTO flow_decisions VALUES(?,?)",(alias,value))
                    db.execute("UPDATE sectors SET picks=?,issue='' WHERE run=? AND period=? AND code=?",(value,rid,period,code))
                    db.execute("DELETE FROM flow_work WHERE run=? AND period=? AND code=?",(rid,period,code))
                else:
                    db.execute("UPDATE sectors SET issue=? WHERE run=? AND period=? AND code=?",(issue,rid,period,code))
                    db.execute("UPDATE flow_work SET state='error' WHERE run=? AND period=? AND code=?",(rid,period,code))

    def result(self,rid,period,code=None):
        with closing(self.connect()) as db:
            run=db.execute("SELECT * FROM runs WHERE id=?",(rid,)).fetchone()
            if not run:
                raise KeyError(rid)
            p=db.execute("SELECT * FROM periods WHERE run=? AND period=?",(rid,period)).fetchone()
            result=dict(run=dict(run),period=period,window=json.loads(p["window"]) if p else None,
                        banner=json.loads(p["banner"]) if p and p["banner"] else None,source=p["source"] if p else run["feed"])
            if code is not None:
                r=db.execute("SELECT * FROM sectors WHERE run=? AND period=? AND code=?",(rid,period,code)).fetchone()
                if not r:
                    raise KeyError(code)
                return {**result,**json.loads(r["summary"]),**json.loads(r["detail"]),
                        "picks":json.loads(r["picks"] or "[]"),"issue":r["issue"]}
            rows=[]
            for r in db.execute("""SELECT s.summary,s.issue,w.state,
                      json_extract(s.picks,'$[0].ticker') ticker,json_extract(s.picks,'$[0].name') name,
                      CASE WHEN json_extract(s.summary,'$.included')=1 THEN json_extract(s.detail,'$.members[0].ticker') END sole,
                      (SELECT json_object('ticker',json_extract(value,'$.ticker'),'name',json_extract(value,'$.name'))
                       FROM json_each(s.detail,'$.members') WHERE json_extract(value,'$.delta')>0
                       ORDER BY json_extract(value,'$.delta') DESC,json_extract(value,'$.ticker') LIMIT 1) leader
                      FROM sectors s LEFT JOIN flow_work w USING(run,period,code) WHERE s.run=? AND s.period=?""",(rid,period)):
                g=json.loads(r["summary"])
                rows.append({**g,"top":{"ticker":r["ticker"],"name":r["name"]} if r["ticker"] else None,
                             "leader":json.loads(r["leader"]) if r["leader"] else None,
                             "sole":r["sole"],"selection_state":r["state"],"issue":r["issue"]})
            return {**result,"sectors":rows,"targets":top_sectors(rows)}


def install(app, service):
    def check(period):
        if period not in market.PERIODS:
            raise HTTPException(422,"지원하지 않는 분석 기간입니다.")
    @app.post("/api/flows/refresh",status_code=202)
    def refresh(period:str="today"):
        check(period)
        return service.refresh(period)

    @app.get("/api/flows/connection")
    def connection():
        return codex_bridge.codex_status(flow_picks.MODEL)

    @app.get("/api/flows/latest")
    def latest(period:str="today"):
        check(period)
        return service.latest(period)

    @app.post("/api/flows/runs",status_code=202)
    def start(period:str="today",rid:str=""):
        check(period)
        rid=rid or service.latest(period)["id"]
        try:
            return {"id":service.submit(rid,period)}
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from None

    @app.post("/api/flows/runs/{rid}/retry",status_code=202)
    def retry(rid:str,period:str="today"):
        return start(period,rid)

    @app.get("/api/flows/runs/{rid}")
    @app.get("/api/flows/runs/{rid}/sectors/{code}")
    def result(rid: str, period: str="today",code: str=None):
        check(period)
        try:
            return service.result(rid,period,code)
        except KeyError:
            raise HTTPException(404,"분석 또는 섹터 결과를 찾을 수 없습니다.") from None

    @app.post("/api/flows/runs/{rid}/sectors/{code}/prioritize",status_code=202)
    def prioritize(rid:str,code:str,period:str="today"):
        check(period)
        try:
            service.submit(rid,period,code)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from None
        return {"queued":True,"id":rid}
