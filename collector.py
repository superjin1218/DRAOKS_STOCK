"""Persistent, issuer-level collection queue for the local dashboard."""
import csv
import logging
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import market_data as market
import research
from codex_bridge import start_workers, stop_workers


LOG = logging.getLogger(__name__)
DAY = 86400
FIRST = {"LRCX", "NVDA", "AMAT", "ASML", "AMD", "KLAC", "INTC", "MU", "ARM", "QCOM"}
ALIASES = {
    "카니발":"CCL", "버크셔해서웨이":"BRK.B", "로열캐리비안":"RCL", "노르웨이지안크루즈":"NCLH",
    "네비우스":"NBIS", "네비우스그룹":"NBIS", "코어위브":"CRWV", "사이퍼디지털":"CIFR", "사이퍼마이닝":"CIFR",
    "램리서치": "LRCX", "램리써치": "LRCX", "엔비디아": "NVDA", "애플": "AAPL",
    "마이크로소프트": "MSFT", "구글": "GOOGL", "알파벳": "GOOGL", "아마존": "AMZN",
    "테슬라": "TSLA", "메타": "META", "인텔": "INTC", "마이크론": "MU", "넷플릭스": "NFLX",
    "어플라이드머티어리얼즈": "AMAT", "어플라이드머티리얼즈": "AMAT", "퀄컴": "QCOM",
    "브로드컴": "AVGO", "팔란티어": "PLTR", "에이에스엠엘": "ASML", "에이엠디": "AMD",
}


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Collection:
    def __init__(self, data_dir, db_path):
        self.data = Path(data_dir)
        self.db = Path(db_path)
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.threads = []

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.db, timeout=20)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def initialize(self):
        self.db.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS securities (
                    ticker TEXT PRIMARY KEY, name TEXT NOT NULL, cik TEXT NOT NULL, kind TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1, exchange TEXT NOT NULL DEFAULT 'Nasdaq');
                CREATE TABLE IF NOT EXISTS jobs (
                    issuer TEXT NOT NULL, stage TEXT NOT NULL, ticker TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'queued', priority INTEGER NOT NULL DEFAULT 0,
                    due REAL NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
                    message TEXT NOT NULL DEFAULT '', updated_at TEXT, PRIMARY KEY(issuer,stage));
                CREATE INDEX IF NOT EXISTS next_job ON jobs(stage, due, priority);
                CREATE TABLE IF NOT EXISTS collection_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                UPDATE jobs SET state='queued',due=0 WHERE state='running';
            """)
            if "exchange" not in {r["name"] for r in conn.execute("PRAGMA table_info(securities)")}:
                conn.execute("ALTER TABLE securities ADD COLUMN exchange TEXT NOT NULL DEFAULT 'Nasdaq'")
            has_catalog = conn.execute("SELECT 1 FROM securities WHERE active=1 LIMIT 1").fetchone()
            version = conn.execute("SELECT value FROM collection_meta WHERE key='roster_file'").fetchone()
        path = self.data / "universe.csv"
        if path.is_file() and (not has_catalog or not version or version["value"] != str(path.stat().st_mtime_ns)):
            with path.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            if not has_catalog or version or (rows and "exchange" in rows[0]):
                self.replace_catalog(rows)
        research.init(self.db)

    def replace_catalog(self, rows, *, publish=False):
        if not rows:
            raise ValueError("빈 상장 목록입니다.")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE securities SET active=0")
            for item in rows:
                ticker, cik = item["ticker"], str(item.get("cik") or "")
                if cik.isdigit():
                    cik = str(int(cik))
                if not cik:
                    previous=conn.execute("SELECT cik FROM securities WHERE ticker=? AND name=?",
                                          (ticker,item["name"])).fetchone()
                    cik=previous["cik"] if previous else ""
                conn.execute("""INSERT INTO securities(ticker,name,cik,kind,active,exchange) VALUES (?,?,?,?,1,?)
                    ON CONFLICT(ticker) DO UPDATE SET name=excluded.name,cik=excluded.cik,
                    kind=excluded.kind,exchange=excluded.exchange,active=1""",
                    (ticker, item["name"], cik, item["kind"], item.get("exchange") or "Nasdaq"))
                for stage in ("financials","research"):
                    if stage == "financials" and not cik:
                        continue
                    conn.execute("""INSERT INTO jobs(issuer,stage,ticker,priority) VALUES (?,?,?,?)
                        ON CONFLICT(issuer,stage) DO NOTHING""", (cik or ticker,stage,ticker,int(ticker in FIRST)))
            # Keep a surviving share class as the collection target after a delisting or ticker change.
            conn.execute("""UPDATE jobs SET ticker=(SELECT ticker FROM securities s WHERE active=1
                            AND coalesce(nullif(s.cik,''),s.ticker)=jobs.issuer ORDER BY ticker LIMIT 1)
                            WHERE NOT EXISTS (SELECT 1 FROM securities s WHERE active=1
                                AND s.ticker=jobs.ticker AND coalesce(nullif(s.cik,''),s.ticker)=jobs.issuer)
                            AND EXISTS (SELECT 1 FROM securities s WHERE active=1
                                AND coalesce(nullif(s.cik,''),s.ticker)=jobs.issuer)""")
            path = self.data / "universe.csv"
            if publish:
                fields = ("ticker","name","cik","kind","exchange")
                current = conn.execute("SELECT ticker,name,cik,kind,exchange FROM securities WHERE active=1 ORDER BY ticker")
                content = market._csv_bytes(fields,(dict(r) for r in current))
                if not path.is_file() or path.read_bytes() != content:
                    market._atomic(path,content)
                conn.executemany("INSERT OR REPLACE INTO collection_meta VALUES (?,?)",
                                 [("catalog_updated_at",timestamp()),("last_catalog_epoch",str(time.time())),
                                  ("catalog_message","나스닥·NYSE·NYSE American 상장 목록 갱신 완료")])
            if path.is_file():
                conn.execute("INSERT OR REPLACE INTO collection_meta VALUES ('roster_file',?)",(str(path.stat().st_mtime_ns),))

    def _symbol_after_change(self, symbol, conn):
        matches=[r["ticker"] for r in market.listing_changes(self.data).values() if r["former_ticker"]==symbol]
        if len(matches)==1 and not conn.execute("SELECT 1 FROM securities WHERE active=1 AND ticker=?",(symbol,)).fetchone():
            return matches[0]
        return symbol

    def search(self, q):
        q = q.strip()
        alias = ALIASES.get(q.replace(" ",""), q).upper()
        with self.connection() as conn:
            alias=self._symbol_after_change(alias,conn)
            alternate = alias.replace("-",".").replace("/",".")
            params = (alias, alternate, q)
            where = """FROM securities WHERE active=1 AND
                (instr(ticker,?)>0 OR ticker=? OR instr(lower(name),lower(?))>0)"""
            total = conn.execute("SELECT count(*) "+where,params).fetchone()[0]
            rows = conn.execute("SELECT ticker,name,kind,cik,exchange "+where+"""
                ORDER BY CASE WHEN ticker=? THEN 0 WHEN ticker=? THEN 1 WHEN lower(name)=lower(?) THEN 2
                WHEN substr(ticker,1,length(?))=? THEN 3
                WHEN ticker IN ('LRCX','AAPL','NVDA','AMD','MSFT') THEN 4 ELSE 5 END,
                length(ticker),ticker LIMIT 35""",(*params,alias,alternate,q,alias,alias)).fetchall()
        exact = bool(rows and (rows[0]["ticker"] in (alias,alternate) or rows[0]["name"].casefold()==q.casefold()))
        return {"items":[dict(r) for r in rows],"total":total,"exact":exact}

    def find(self, ticker):
        with self.connection() as conn:
            symbol = self._symbol_after_change(ticker.strip().upper(),conn)
            r = conn.execute("""SELECT ticker,name,cik,kind,exchange FROM securities WHERE active=1
                AND ticker IN (?,?) ORDER BY ticker=? DESC LIMIT 1""",
                (symbol,symbol.replace("-",".").replace("/","."),symbol)).fetchone()
            return dict(r) if r else None

    def prioritize(self, security):
        with self.connection() as conn:
            conn.execute("UPDATE jobs SET priority=2 WHERE issuer=? AND state!='running'",
                         (security["cik"] or security["ticker"],))
        self.wake.set()

    def status(self, security=None):
        with self.connection() as conn:
            if not security:
                counts = [dict(r) for r in conn.execute("""SELECT stage,state,count(*) AS count
                    FROM jobs j JOIN securities s ON s.ticker=j.ticker AND s.active=1
                    AND coalesce(nullif(s.cik,''),s.ticker)=j.issuer GROUP BY stage,state""")]
                return {"total":conn.execute("SELECT count(*) FROM securities WHERE active=1").fetchone()[0],
                        "jobs":counts, "catalog":dict(conn.execute("SELECT key,value FROM collection_meta"))}
            rows = [dict(r) for r in conn.execute("SELECT stage,state,message,updated_at FROM jobs WHERE issuer=?",
                                                  (security["cik"] or security["ticker"],))]
        states = {r["state"] for r in rows}
        state = next((s for s in ("running","error","partial","queued","done") if s in states), "queued")
        messages=[r["message"] for r in rows if r["message"]]
        if not security["cik"]:
            bank=any(r["ticker"]==security["ticker"] for r in market._csv(self.data/"fdic_bank_review.csv"))
            messages.insert(0,"FDIC 분기 공시로 재무를 확인합니다." if bank else "SEC 발행사 식별번호 확인 대기")
        return {"status":state, "stages":rows, "message":" · ".join(messages),
                "updated_at":max((r["updated_at"] for r in rows if r["updated_at"]),default=None)}

    def _claim(self, stage):
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("""SELECT j.issuer,j.attempts,s.ticker,s.cik,s.name FROM jobs j
                JOIN securities s ON s.ticker=j.ticker AND s.active=1 AND coalesce(nullif(s.cik,''),s.ticker)=j.issuer
                WHERE j.stage=? AND j.due<=? AND j.state!='running'
                ORDER BY j.priority DESC, j.due, s.ticker LIMIT 1""", (stage,time.time())).fetchone()
            if row:
                conn.execute("UPDATE jobs SET state='running',message='',updated_at=? WHERE stage=? AND issuer=?",
                             (timestamp(),stage,row["issuer"]))
        return dict(row) if row else None

    def process(self, stage, job):
        symbol, cik, name = job["ticker"],job["cik"],job["name"]
        state, message, delay = "done", "", DAY
        try:
            if stage == "financials":
                data = market.sync_company(symbol,name,cik,self.data)
                meta = data.get("metadata",{})
                if meta.get("partial") or meta.get("sync_error") or not (data["fundamentals"] or data.get("reported_results")):
                    state, message = "partial", meta.get("sync_error") or (data.get("financial_availability") or {}).get("message") or "일부 공시 자료가 미수집 상태입니다."
            else:
                packet = market.load_company(symbol,cik,self.data)
                profile = research.enrich(self.db,symbol,name,cik,context=packet)
                if not profile.get("classification") or not profile.get("peers"):
                    state, message = "partial", "세부 업종 또는 경쟁 관계 검토 대기"
                delay = 7 * DAY
        except Exception as exc:
            LOG.warning("%s %s: %s",stage,symbol,exc)
            state = "error"
            message = "공시 수집 재시도 예정" if stage == "financials" else "리서치 재시도 예정"
            delay = min(DAY, 300 * 2 ** min(8,job["attempts"]))
        with self.connection() as conn:
            conn.execute("""UPDATE jobs SET state=?,message=?,due=?,updated_at=?,priority=0,attempts=?
                WHERE issuer=? AND stage=?""", (state,message,time.time()+delay,timestamp(),
                job["attempts"]+1 if state=="error" else 0,job["issuer"],stage))
        return state

    def _worker(self, stage):
        while not self.stop.is_set():
            try:
                if stage == "research":
                    account=research.codex_status()
                    if not account.get("authenticated") or not account.get("model_verified"):
                        self.stop.wait(20)
                        continue
                job = self._claim(stage)
                if job:
                    state = self.process(stage,job)
                    if state == "error":
                        self.stop.wait(15)
                    continue
            except Exception:
                LOG.exception("Background %s",stage)
            self.wake.wait(5)
            self.wake.clear()

    def _update_catalog(self):
        while not self.stop.is_set():
            with self.connection() as conn:
                row = conn.execute("SELECT value FROM collection_meta WHERE key='last_catalog_epoch'").fetchone()
                expanded = conn.execute("SELECT 1 FROM securities WHERE active=1 AND exchange='NYSE American' LIMIT 1").fetchone()
            if expanded and row and time.time()-float(row[0]) < DAY:
                self.stop.wait(300)
                continue
            try:
                rows=market.fetch_universe(self.data)
                # A broken directory response must never replace the last complete local universe.
                if len(rows) < 1000 or {r["exchange"] for r in rows} != {"Nasdaq","NYSE","NYSE American"}:
                    raise ValueError("종목 목록이 불완전합니다.")
                self.replace_catalog(rows,publish=True)
                try:
                    research.refresh_industries(self.db,market.fetch_industries(rows,self.data))
                except Exception as exc:
                    LOG.warning("Nasdaq industry refresh: %s",exc)
                delay = DAY
            except Exception as exc:
                LOG.warning("US listing directory refresh: %s",exc)
                with self.connection() as conn:
                    conn.execute("INSERT OR REPLACE INTO collection_meta VALUES ('catalog_message',?)",
                                 ("저장된 미국 상장 목록 사용 중",))
                delay = 3600
            self.stop.wait(delay)

    def start(self):
        start_workers()
        for name,target,args in (("nasdaq",self._update_catalog,()),
                                 ("sec",self._worker,("financials",)),("graph",self._worker,("research",))):
            thread=threading.Thread(name=name,target=target,args=args,daemon=True)
            thread.start()
            self.threads.append(thread)
        scripts=["collect_research_filings","collect_filing_window","restore_filing_feeds","collect_dividends","collect_indicators","collect_bank_peers","collect_statement_revenue",
                 "collect_mineral_filings","screen_compute_roles","refresh_industry_classifications",
                 "refresh_latest_facts","build_cover_shares","build_peer_screen","collect_listing_financials","latest_listing_financials","build_diligence_register"]
        if market.yahoo_enabled():
            scripts.extend(("collect_listing_closes","collect_yahoo_valuation"))
        for script in scripts:
            thread=threading.Thread(name=script,target=self._refresh_source,args=(script,),daemon=True)
            thread.start()
            self.threads.append(thread)

    def _refresh_source(self, script):
        root=Path(__file__).resolve().parent
        marker=self.db.parent/(script+".updated")
        while not self.stop.is_set():
            interval=3600 if script in {"build_diligence_register","refresh_latest_facts","collect_listing_closes","latest_listing_financials"} else DAY
            if marker.exists() and time.time()-marker.stat().st_mtime<interval:
                self.stop.wait(300)
                continue
            if script in {"collect_listing_financials","latest_listing_financials"}:
                db="latest_listing_financials" if script=="latest_listing_financials" else "listing_financial_review"
                files=[self.data/(db+".sqlite3"+s) for s in ("","-wal")]
                if any(f.exists() and time.time()-f.stat().st_mtime<180 for f in files):
                    self.stop.wait(60)
                    continue
            entry="collect_listing_financials" if script=="latest_listing_financials" else script
            cmd=[sys.executable,"-X","utf8","-u",str(root/"tools"/(entry+".py")),"--data",str(self.data.resolve())]
            if script in {"collect_research_filings","collect_filing_window"}:
                cmd+=["--cache",str(self.db.parent.parent/".cache"/"filing-research")]
            elif script in {"refresh_industry_classifications","build_diligence_register"}:
                cmd+=["--graph",str(self.db.resolve())]
            elif script=="collect_listing_financials":
                cmd+=["--force"]
            elif script=="latest_listing_financials":
                cmd+=["--latest","--force"]
            elif script=="collect_listing_closes":
                cmd+=["--refresh"]
            elif script=="build_cover_shares":
                cmd+=["--since-days","14"]
            try:
                with (self.db.parent/(script+".log")).open("ab") as log:
                    child=subprocess.Popen(cmd,cwd=root,stdout=log,stderr=subprocess.STDOUT,
                                           creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                    try:
                        while child.poll() is None and not self.stop.wait(1):
                            pass
                    finally:
                        if child.poll() is None:
                            child.terminate()
                            child.wait(timeout=10)
                if child.returncode==0:
                    marker.touch()
            except (OSError,subprocess.SubprocessError):
                LOG.exception("Background %s",script)
            self.stop.wait(300)

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.threads:
            stop_workers()
        for thread in self.threads:
            thread.join(timeout=2 if thread.name.startswith("collect_") else .25)
