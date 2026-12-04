"""Persistent report requests, Codex research, independent audit, and atomic publication."""
import hashlib
import json
import logging
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Annotated, TypedDict
from uuid import uuid4

import codex_bridge
from market_data import _atomic
from report_methods import ROLES, build_model, select_profile
from report_research import LANES, investigate, review


LOG = logging.getLogger(__name__)
ARTIFACTS = {"report.html", "report.pdf", "comparison.html", "comparison.pdf"}
PUBLISHED = ("ready","limited")
EDITION = "newspaper-2p"


def _merge(left, right):
    return {**left, **right}


class _State(TypedDict, total=False):
    report_id: str
    investigations: Annotated[dict, _merge]
    model: dict
    reviewed: dict
    checks: list
    role_log: list
    article: dict
    coverage: dict
    outcome: str


class LoginRequired(RuntimeError):
    pass


class Interrupted(RuntimeError):
    pass


def _save(path, value):
    _atomic(path,json.dumps(value,ensure_ascii=False,allow_nan=False,default=str).encode())


def _version(fingerprint):
    return hashlib.sha256((EDITION+":"+str(fingerprint)).encode()).hexdigest()


def _logged_in():
    account = codex_bridge.codex_status()
    return account.get("authenticated") and account.get("model_verified")


def _role_log(evidence, audited, model, checks):
    outcomes = {
        "A00":f"사업 분류 {model['profile_name']} · 네 개 조사 묶음",
        "A01":f"{evidence['company']['ticker']} · CIK {evidence['company'].get('cik')}",
        "A02":f"기준일까지 공시 {len(evidence['filings'])}건 · 근거 {len(evidence['sources'])}개",
        "A03":f"공시 관측값 {len(evidence['facts']):,}개",
        "A18":f"전망 시나리오 {len(model.get('scenarios',{}))}개",
        "A19":str(model.get('valuation',{}).get('reason') or model.get('valuation',{}).get('status','자료 부족')),
        "A21":f"독립 계산 검사 {len(model.get('checks',[]))}개",
        "A22":f"원문 인용 대조 및 승인 · 검증 항목 {len(checks)}개",
        "A23":"기사 두 면을 웹과 A4 PDF로 조판",
        "A24":"감사를 통과한 조사와 재무모델을 기업 분석 기사로 편집",
        "A25":"경쟁·희석·증설·고객 공시 네 분야를 둘째 면에 편집",
    }
    result = []
    for key,role in ROLES.items():
        if key in audited:
            row = audited[key]
            count = len(row["findings"]) + len(row["observations"])
            state = "verified" if count else "unavailable"
            detail = f"원문 대조 {count}건" if count else " · ".join(row["gaps"][:2]) or "확인된 근거 없음"
        else:
            state, detail = "completed", outcomes.get(key,"해당 근거 미확인")
        result.append(dict(id=key,name=role["name"],status=state,skills=role["skills"],detail=detail))
    return result


class ReportService:
    def __init__(self, data_dir, runtime_dir):
        self.data = Path(data_dir)
        self.root = Path(runtime_dir)/"reports"
        self.db = self.root/"jobs.sqlite3"
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.worker = None

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.db,timeout=15)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def initialize(self):
        self.root.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.executescript("""
              PRAGMA journal_mode=WAL;
              CREATE TABLE IF NOT EXISTS reports(
                id TEXT PRIMARY KEY, ticker TEXT NOT NULL, item TEXT NOT NULL, as_of TEXT NOT NULL,
                fingerprint TEXT NOT NULL, state TEXT NOT NULL, stage TEXT NOT NULL DEFAULT '',
                message TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL,
                due REAL NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
                UNIQUE(ticker,as_of,fingerprint));
              CREATE INDEX IF NOT EXISTS report_queue ON reports(state,due);
              CREATE TABLE IF NOT EXISTS report_inputs(
                ticker TEXT, as_of TEXT, fingerprint TEXT, report_id TEXT NOT NULL,
                PRIMARY KEY(ticker,as_of,fingerprint));
            """)
            db.execute("BEGIN IMMEDIATE")
            columns = {r["name"] for r in db.execute("PRAGMA table_info(reports)")}
            if "phase" not in columns:
                db.execute("ALTER TABLE reports ADD COLUMN phase TEXT NOT NULL DEFAULT ''")
            if "edition" not in columns:
                db.execute("ALTER TABLE reports ADD COLUMN edition TEXT NOT NULL DEFAULT 'archive'")
                db.execute("ALTER TABLE reports ADD COLUMN source_id TEXT")
            db.execute("""UPDATE reports SET edition=? WHERE edition IN ('archive','newspaper')
                          AND state IN ('queued','running','waiting_auth')""",(EDITION,))

    def start(self):
        self.worker = threading.Thread(target=self._run,daemon=True,name="reports")
        self.worker.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.worker:
            self.worker.join(timeout=6)

    def submit(self, item, as_of=None, *, regenerate_from=None):
        from report_evidence import fingerprint
        from report_routes import completed_session
        day = completed_session(as_of).isoformat()
        version = _version(fingerprint(item,day,self.data))
        if regenerate_from is not None:
            prior = self.status(regenerate_from)
            if not prior or prior["ticker"] != item["ticker"] or prior["state"] not in PUBLISHED:
                raise ValueError("다시 생성할 종목의 발행본을 찾을 수 없습니다.")
            version = _version(f"{regenerate_from}/{version}")
        return self._enqueue(item, day, version)

    def reedit(self, report_id):
        """Issue a new edition using the audited snapshot and supplements available by its cutoff."""
        from report_evidence import coverage_sources
        from report_routes import session_close
        with self.connect() as db:
            source = db.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone()
        if not source or source["state"] not in PUBLISHED:
            raise ValueError("발행된 원본을 찾을 수 없습니다.")
        item = json.loads(source["item"])
        extra = coverage_sources(self.data,item.get("cik"),session_close(source["as_of"]))
        version = _version(json.dumps([report_id,extra],ensure_ascii=False,sort_keys=True))
        return self._enqueue(item, source["as_of"], version, report_id)

    def _enqueue(self, item, day, version, source_id=None):
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT id,state FROM reports WHERE ticker=? AND as_of=? AND fingerprint=?",
                                  (item["ticker"],day,version)).fetchone()
            if not existing:
                existing = db.execute("""SELECT r.id,r.state FROM report_inputs i JOIN reports r ON r.id=i.report_id
                    WHERE i.ticker=? AND i.as_of=? AND i.fingerprint=?""",(item["ticker"],day,version)).fetchone()
            if not existing and not source_id:
                existing = db.execute("""SELECT id,state FROM reports WHERE ticker=? AND as_of=?
                    AND edition=? AND source_id IS NULL
                    AND state IN ('queued','running','waiting_auth') ORDER BY created DESC LIMIT 1""",
                                      (item["ticker"],day,EDITION)).fetchone()
            if existing:
                rid = existing["id"]
                if existing["state"] == "failed":
                    db.execute("UPDATE reports SET state='queued',message='',due=0,attempts=0,updated=? WHERE id=?",(now,rid))
            else:
                rid = uuid4().hex
                db.execute("""INSERT INTO reports(id,ticker,item,as_of,fingerprint,state,created,updated,edition,source_id)
                    VALUES(?,?,?,?,?,'queued',?,?,?,?)""",
                    (rid,item["ticker"],json.dumps(item,ensure_ascii=False),day,version,now,now,EDITION,source_id))
        self.wake.set()
        return self.status(rid)

    def _public(self, row):
        if row is None:
            return None
        rid = row["id"]
        ready = row["state"] in PUBLISHED
        return dict(report_id=rid,ticker=row["ticker"],as_of=row["as_of"],state=row["state"],
                    phase=row["phase"],stage=row["stage"],message=row["message"],updated=row["updated"],
                    html_url=f"/api/reports/{rid}/html" if ready else None,
                    pdf_url=f"/api/reports/{rid}/pdf" if ready else None,
                    comparison_url=f"/api/reports/{rid}/comparison.pdf" if ready and (self.root/rid/"comparison.pdf").is_file() else None)

    def status(self,rid):
        with self.connect() as db:
            return self._public(db.execute("SELECT * FROM reports WHERE id=?",(rid,)).fetchone())

    def listing(self,ticker):
        with self.connect() as db:
            history = [self._public(row) for row in db.execute("""SELECT * FROM reports WHERE ticker=?
                       AND state IN ('ready','limited') ORDER BY as_of DESC,created DESC""",(ticker,))]
            active = db.execute("""SELECT * FROM reports WHERE ticker=? AND state IN ('queued','running','waiting_auth')
                                   ORDER BY created DESC LIMIT 1""",(ticker,)).fetchone()
            last = db.execute("SELECT * FROM reports WHERE ticker=? ORDER BY created DESC LIMIT 1",(ticker,)).fetchone()
            return dict(latest=history[0] if history else None,history=history,active=self._public(active),
                        failed=self._public(last) if last and last["state"]=="failed" else None)

    def artifact(self,rid,name):
        if name not in ARTIFACTS:
            return None
        result = self.status(rid)
        if result and result["state"] in PUBLISHED:
            path = self.root/rid/name
            if path.is_file():
                return path
        return None

    def _update(self,rid,**updates):
        updates["updated"] = time.time()
        with self.connect() as db:
            sql = ",".join(k+"=?" for k in updates)
            db.execute(f"UPDATE reports SET {sql} WHERE id=?",(*updates.values(),rid))

    def _run(self):
        # One OS-released SQLite write lock elects a worker, including across overlapping restarts.
        with closing(sqlite3.connect(self.root/"worker-lock.sqlite3",timeout=.5)) as leader:
            while not self.stop.is_set():
                try:
                    leader.execute("BEGIN IMMEDIATE")
                    break
                except sqlite3.OperationalError:
                    self.stop.wait(1)
            if self.stop.is_set():
                return
            with self.connect() as db:
                db.execute("UPDATE reports SET state='queued',due=0 WHERE state='running'")
            while not self.stop.is_set():
                with self.connect() as db:
                    row = db.execute("""SELECT * FROM reports WHERE state IN ('queued','waiting_auth')
                        AND due<=? ORDER BY created LIMIT 1""",(time.time(),)).fetchone()
                if not row:
                    self.wake.wait(1.5)
                    self.wake.clear()
                    continue
                self._execute(dict(row))

    def _execute(self,row):
        from newspaper_editor import InsufficientEvidence
        rid = row["id"]
        try:
            if not _logged_in():
                raise LoginRequired()
            self._update(rid,state="running",message="마지막으로 완료한 단계에서 조사를 진행합니다.")
            outcome = self._graph(row)
            self._update(rid,state=outcome,stage="발행 완료",message="기업 분석 기사와 A4 두 장 PDF가 발행됐습니다.")
        except LoginRequired:
            self._update(rid,state="waiting_auth",message="데이터 연결에서 Codex 로그인과 모델을 확인하세요.",due=time.time()+15)
        except InsufficientEvidence as exc:
            self._update(rid,state="failed",stage="근거 자료 부족",message=str(exc))
        except Exception as exc:
            if self.stop.is_set() or isinstance(exc,Interrupted):
                self._update(rid,state="queued",due=0,message="다음 실행에서 이어갑니다.")
                return
            if isinstance(exc,RuntimeError) and not _logged_in():
                self._update(rid,state="waiting_auth",due=time.time()+15,message="Codex 로그인 후 자동으로 이어갑니다.")
                return
            tries = row["attempts"]+1
            LOG.exception("Report %s (%s)",rid,row["ticker"])
            self._update(rid,state="queued" if tries<3 else "failed",attempts=tries,due=time.time()+15*tries,
                         message=str(exc)[:280] or "조사 단계 실행 실패")

    def _graph(self,row):
        from langgraph.checkpoint.sqlite import SqliteSaver
        from langgraph.graph import END, START, StateGraph
        from report_evidence import collect_evidence, coverage_sources
        from report_routes import session_close
        from report_coverage import compact_coverage, prepare_coverage
        from newspaper_editor import prepare_article
        from newspaper_render import NewspaperOverflow, render_newspaper
        rid = row["id"]
        item, day = json.loads(row["item"]), row["as_of"]
        folder = self.root/rid
        folder.mkdir(exist_ok=True)
        evidence_path = folder/"evidence.json"
        snapshot = {}

        def data():
            if not snapshot:
                snapshot.update(json.loads(evidence_path.read_text(encoding="utf8")))
            return snapshot

        def stage(phase,name):
            if self.stop.is_set():
                raise Interrupted()
            self._update(rid,phase=phase,stage=name)

        def reuse(state):
            stage("evidence","기존 발행본의 기준일 자료·감사 기록 확인")
            source = self.root/row["source_id"]
            evidence = json.loads((source/"evidence.json").read_text(encoding="utf8"))
            record = json.loads((source/"research-audit.json").read_text(encoding="utf8"))
            if (evidence["as_of"] != day or evidence["company"]["ticker"] != item["ticker"]
                    or str(evidence["company"].get("cik")) != str(item.get("cik"))):
                raise ValueError("원본 자료의 종목 또는 기준일이 일치하지 않습니다.")
            extra = coverage_sources(self.data,item.get("cik"),session_close(day))
            if extra:
                by_id = {s["id"]:s for s in evidence.get("coverage_sources",[])}
                by_id.update((s["id"],s) for s in extra)
                evidence["coverage_sources"] = list(by_id.values())
            _save(evidence_path,evidence)
            audited, model, checks = record["approved"], record["model"], record["checks"]
            return dict(reviewed=audited,model=model,checks=checks)

        def collect(state):
            stage("evidence","공시·기준일·주석 확인")
            if not evidence_path.exists():
                _save(evidence_path,collect_evidence(item,day,self.data,self.root.parent))
            resolved = data().get("input_fingerprint")
            if resolved:
                with self.connect() as db:
                    db.execute("INSERT OR REPLACE INTO report_inputs VALUES(?,?,?,?)",
                               (item["ticker"],day,_version(resolved),rid))
            return {}

        def lane_node(name, roles):
            def run(state):
                stage("research","사업·회계·재무위험 병렬 조사")
                return {"investigations":investigate(item,data(),name,roles)}
            return run

        def project(state):
            stage("research","시나리오 계산과 반증")
            e = data()
            model = build_model(item,e,state["investigations"])
            packet = {"valuation":model.get("valuation"),"gaps":model.get("gaps",[])[:8],
                      "proposals":[f["claim"] for r in state["investigations"].values() for f in r["findings"]][:20]}
            return {"investigations":investigate(item,e,"challenge",("A20",),packet)}

        def audit(state):
            stage("review","원문 인용·모델 독립 감사")
            e = data()
            audited, rejected = review(state["investigations"],e)
            model = build_model(item,e,audited)
            for attempt in range(2):
                for check in model.get("checks",[]):
                    if check.get("status") != "fail":
                        continue
                    name = check["name"]
                    owner = "A14" if "주식" in name or "희석" in name else "A13" if "부채" in name else "A15" if "현금" in name else "A04"
                    rejected.setdefault(owner,[]).append(name+" · "+check.get("detail",""))
                if not rejected:
                    break
                stage("review",f"근거 재조사 {attempt+1}/2")
                repaired = {}
                with ThreadPoolExecutor(max_workers=4) as pool:
                    pending = []
                    for lane, roles in {**LANES,"challenge":("A20",)}.items():
                        targets = tuple(r for r in roles if r in rejected)
                        if targets:
                            pending.append(pool.submit(investigate,item,e,lane,targets,{r:rejected[r] for r in targets}))
                    for future in pending:
                        repaired.update(future.result())
                extra, rejected = review(repaired,e)
                for r,v in extra.items():
                    for kind in ("findings","observations","gaps"):
                        for entry in v[kind]:
                            if kind == "observations":
                                identity = ("metric","period","scope")
                                audited[r][kind] = [prior for prior in audited[r][kind]
                                    if any(prior.get(k) != entry.get(k) for k in identity)]
                            if entry not in audited[r][kind]:
                                audited[r][kind].append(entry)
                model = build_model(item,e,audited)
            checks = list(model.get("checks",[]))
            count = sum(len(v["findings"])+len(v["observations"]) for v in audited.values())
            checks.append(dict(name="독립 원문 인용 감사",status="pass" if count else "unavailable",
                               detail=f"원문과 의미가 일치한 조사 결과 {count}건"))
            return dict(model=model, reviewed=audited, checks=checks)

        def edit(state, revision=None):
            stage("edit","1면 사업·실적·주당가치 편집")
            roles = _role_log(data(),state["reviewed"],state["model"],state["checks"])
            if revision is None and row["attempts"] and "기사 근거 검증" in row["message"]:
                revision = row["message"]
            if row["source_id"] and revision is None:
                source_spec = self.root/row["source_id"]/"report-spec.json"
                if source_spec.exists():
                    prior = json.loads(source_spec.read_text(encoding="utf8"))
                    if prior.get("edition") == "newspaper":
                        verdict = prior.get("article_audit",{}).get("semantic_verdict",{})
                        if not prior.get("page2") and verdict.get("supported") and verdict.get("table_supported"):
                            return {"article":prior,"role_log":roles}
                        prior_copy = {k:prior[k] for k in ("headline","lead","paragraphs","table")}
                        revision = ("이미 근거를 대조한 기사다. 주요 수치와 관찰 조건은 지키되 문장 흐름을 다듬어라. "
                                    "제목은 숫자 없이 회사와 질문을 짚고 리드는 첫 두 문장 안에 사업과 질문의 이유를 밝혀라. "
                                    "표에 실린 금액은 본문에서 반복하지 말고 그 돈이 묶이거나 풀리는 이유를 설명하라. "
                                    "마지막은 다음 공시에서 시장의 기대를 뒤집을 구체적인 조건으로 끝내라. "
                                    +json.dumps(prior_copy,ensure_ascii=False))
            article = prepare_article(item,data(),state["reviewed"],state["model"],state["checks"],roles,revision=revision)
            return {"article":article,"role_log":roles}

        def cover(state):
            stage("edit","2면 경쟁·희석·증설·고객 공시 조사와 원문 검증")
            prior_dir = self.root/row["source_id"] if row["source_id"] else None
            coverage = prepare_coverage(item,data(),data_dir=self.data,runtime_dir=self.root.parent,
                                        checkpoint_dir=folder,prior_dir=prior_dir)
            if len(coverage["sections"]) != 4:
                raise ValueError("2면 전문 조사 네 분야가 모두 필요합니다.")
            return {"coverage":coverage}

        def publish(state):
            model, checks = state["model"],state["checks"]
            # An unfinished legacy checkpoint can resume directly at publish.
            if not state.get("article"):
                state = {**state,**edit(state)}
            coverage = state.get("coverage") or cover(state)["coverage"]
            # The renderer can be interrupted after the short copy passes review.
            # Reuse it only for the same approved text and source links.
            print_copy = folder/"coverage-print.json"
            approved_digest = hashlib.sha256(json.dumps(coverage["sections"],sort_keys=True,
                ensure_ascii=False).encode()).hexdigest()
            if print_copy.is_file():
                cached = json.loads(print_copy.read_text(encoding="utf8"))
                if cached.get("approved_digest")==approved_digest:
                    coverage = dict(coverage,sections=cached["sections"],
                                    audit=dict(coverage["audit"],print_edit=cached["print_edit"]))
            first = state["article"]
            for attempt in range(3):
                stage("publish","웹 조판·A4 두 장 분량 검사")
                article = dict(first,page2={k:v for k,v in coverage.items() if k in ("sections","sources")},page_count=2)
                try:
                    render_newspaper(article,folder)
                    break
                except NewspaperOverflow as exc:
                    if attempt == 2:
                        raise
                    if exc.page_number == 2:
                        stage("edit","검증된 2면 원고 축약·대조")
                        coverage = compact_coverage(coverage,str(exc))
                        _save(print_copy,dict(approved_digest=approved_digest,sections=coverage["sections"],
                                              print_edit=coverage["audit"]["print_edit"]))
                    else:
                        copy = {k:first[k] for k in ("headline","lead","paragraphs","table") if k in first}
                        first = edit(state,revision=f"{exc}. 이전 원고: "+json.dumps(copy,ensure_ascii=False))["article"]
            if not all((folder/p).is_file() for p in ("report.html","report.pdf")):
                raise RuntimeError("발행할 HTML/PDF를 확인할 수 없습니다.")
            checks = [c for c in article.get("publication_checks",checks) if c["name"] != "2면 전문 조사 원문 대조"]
            beats = coverage["audit"].get("beats",{})
            verified = sum(bool(b["approved"]) for b in beats.values())
            checks.append(dict(name="2면 전문 조사 원문 대조",status="pass" if verified==4 else "unavailable",
                               detail=f"원문으로 확인된 분야 {verified}/4"))
            roles = [r.copy() for r in state["role_log"]]
            for b in beats.values():
                for r in roles:
                    if r["id"] == b["role"]:
                        r["detail"] += f" · 2면 원문 대조 {len(b['approved'])}건"
                        if b["approved"]:
                            r["status"] = "verified"
            article["publication_checks"] = checks
            _save(folder/"report-spec.json",dict(article,edition="newspaper"))
            _save(folder/"research-audit.json",{"engine":"LangGraph / Codex OAuth","roles":roles,
                  "source_report_id":row["source_id"],"approved":state["reviewed"],"model":model,"checks":checks,
                  "coverage_audit":coverage["audit"]})
            limited = (verified!=4 or model.get("valuation",{}).get("status") in {None,"unavailable","withheld"} or
                       any(c["status"] in {"fail","failed","error","rejected"} for c in checks) or
                       not any(c["name"]=="독립 원문 인용 감사" and c["status"]=="pass" for c in checks))
            return {"outcome":"limited" if limited else "ready"}

        graph = StateGraph(_State)
        graph.add_node("collect",collect)
        graph.add_node("reuse",reuse)
        graph.add_edge(START,"reuse" if row["source_id"] else "collect")
        for lane,roles in LANES.items():
            graph.add_node(lane,lane_node(lane,roles))
            graph.add_edge("collect",lane)
        graph.add_node("project",project)
        graph.add_edge(list(LANES),"project")
        graph.add_node("audit",audit)
        graph.add_edge("project","audit")
        graph.add_node("edit",edit)
        graph.add_edge("audit","edit")
        graph.add_edge("reuse","edit")
        graph.add_node("publish",publish)
        graph.add_node("coverage",cover)
        graph.add_edge("audit","coverage")
        graph.add_edge("reuse","coverage")
        graph.add_edge(["edit","coverage"],"publish")
        graph.add_edge("publish",END)
        config = {"configurable":{"thread_id":rid},"max_concurrency":4}
        with SqliteSaver.from_conn_string(str(folder/"checkpoints.sqlite3")) as saver:
            pipeline = graph.compile(checkpointer=saver)
            previous = pipeline.get_state(config)
            if previous.values.get("outcome") and not previous.next:
                spec = json.loads((folder/"report-spec.json").read_text(encoding="utf8"))
                if spec.get("page_count")==2:
                    return previous.values["outcome"]
                return publish(previous.values)["outcome"]
            result = pipeline.invoke(None if previous.values else {"report_id":rid},config)
            return result["outcome"]
