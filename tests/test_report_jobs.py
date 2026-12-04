import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
import report_jobs as jobs
import report_research as researchers


@pytest.fixture
def coverage(monkeypatch):
    calls = []
    def prepare(item,evidence,**kwargs):
        calls.append(kwargs.get("revision"))
        sections = [dict(title=k,body="근거 확인") for k in ("경쟁","희석","증설","고객")]
        return dict(sections=sections,audit={"calls":len(calls)})
    monkeypatch.setattr("report_coverage.prepare_coverage",prepare)
    return calls


def test_checkpoints_resume_after_parallel_failure(tmp_path,monkeypatch,coverage):
    service = jobs.ReportService(tmp_path,tmp_path)
    service.initialize()
    symbol = dict(ticker="TEST",cik="123",name="Example")
    monkeypatch.setattr("report_evidence.fingerprint",lambda *args:"inputs-v1")
    with ThreadPoolExecutor(4) as pool:
        ids = list(pool.map(lambda _:service.submit(symbol,"2025-11-19")["report_id"],range(5)))
    assert len(set(ids)) == 1
    rid = ids[0]
    def execute():
        with service.connect() as db:
            row = dict(db.execute("SELECT * FROM reports WHERE id=?",(rid,)).fetchone())
        service._execute(row)

    monkeypatch.setattr(jobs,"_logged_in",lambda:False)
    execute()
    assert service.status(rid)["state"] == "waiting_auth"
    monkeypatch.setattr(jobs,"_logged_in",lambda:True)
    calls = []
    lock = threading.Lock()
    def research(item,e,lane,roles,context=None):
        with lock:
            calls.append(lane)
            if lane == "events" and calls.count(lane)==1:
                raise RuntimeError("transient")
        return {r:{"findings":[],"observations":[],"gaps":["검토 자료 부족"]} for r in roles}
    monkeypatch.setattr(jobs,"investigate",research)
    monkeypatch.setattr("report_evidence.collect_evidence",lambda *a:dict(company=symbol,as_of=a[1],facts=[],filings=[],sources=[],
                                                                         input_fingerprint="updated-at-collection"))
    monkeypatch.setattr(jobs,"build_model",lambda *a:dict(profile_name="확인 중",valuation={"status":"withheld"}))
    monkeypatch.setattr("newspaper_editor.prepare_article",lambda *a,**kw:{"headline":"테스트 기사"})
    def render(spec,folder):
        (folder/"report.html").write_text("HTML")
        (folder/"report.pdf").write_bytes(b"%PDF")
    monkeypatch.setattr("newspaper_render.render_newspaper",render)
    execute()
    assert service.status(rid)["state"] == "queued"
    assert service.artifact(rid,"report.pdf") is None
    restarted = jobs.ReportService(tmp_path,tmp_path)
    restarted.initialize()
    service = restarted
    execute()
    assert service.status(rid)["state"] == "limited"
    assert calls.count("accounting") == calls.count("industry") == calls.count("capital") == 1
    assert calls.count("events")==2
    assert service.listing("TEST")["latest"]["report_id"] == rid
    assert service.artifact(rid,"report.pdf").is_file()
    assert service.artifact(rid,"../jobs.sqlite3") is None
    monkeypatch.setattr("report_evidence.fingerprint",lambda *args:"updated-at-collection")
    assert service.submit(symbol,"2025-11-19")["report_id"]==rid
    monkeypatch.setattr("report_evidence.fingerprint",lambda *args:"new-amendment")
    assert service.submit(symbol,"2025-11-19")["report_id"]!=rid
    assert service.listing("TEST")["latest"]["report_id"]==rid


def test_archived_edition_is_reedited_from_approved_snapshot(tmp_path,monkeypatch,coverage):
    from newspaper_render import NewspaperOverflow

    service = jobs.ReportService(tmp_path,tmp_path)
    service.initialize()
    symbol = dict(ticker="TEST",cik="123",name="Example")
    evidence = dict(company=symbol,as_of="2025-11-19",filings=[],facts=[],sources=[])
    audit = dict(approved={},model=dict(profile_name="제조업",valuation={"status":"withheld"}),checks=[])
    old = service.root/"historical"
    old.mkdir()
    for name,record in [("evidence",evidence),("research-audit",audit)]:
        (old/(name+".json")).write_text(json.dumps(record),encoding="utf8")
    (old/"report.pdf").write_bytes(b"archived PDF")
    with service.connect() as db:
        db.execute("""INSERT INTO reports(id,ticker,item,as_of,fingerprint,state,created,updated)
                      VALUES('historical','TEST',?,'2025-11-19','old-version','ready',0,0)""",(json.dumps(symbol),))
    assert service.listing("TEST")["latest"]["report_id"]=="historical"
    rid = service.reedit("historical")["report_id"]
    assert rid != "historical" and service.reedit("historical")["report_id"] == rid
    calls = []
    def prepare(item, evidence_arg, reviewed, model, checks, roles, revision=None):
        assert evidence_arg == evidence and reviewed == audit["approved"] and model == audit["model"]
        assert {r["id"] for r in roles} >= {"A22","A23","A24"}
        calls.append(revision)
        return {"headline":"짧은 제목" if revision else "긴 제목","lead":"리드","paragraphs":["본문"],"table":{}}
    def render(article,folder):
        if article["headline"] == "긴 제목":
            raise NewspaperOverflow("마지막 세 줄이 넘칩니다")
        (folder/"report.pdf").write_bytes(b"new PDF")
        (folder/"report.html").write_text("new HTML")
    monkeypatch.setattr("newspaper_editor.prepare_article",prepare)
    monkeypatch.setattr("newspaper_render.render_newspaper",render)
    monkeypatch.setattr(jobs,"_logged_in",lambda:True)
    with service.connect() as db:
        row = dict(db.execute("SELECT * FROM reports WHERE id=?",(rid,)).fetchone())
    service._execute(row)
    assert calls[0] is None and "세 줄" in calls[1]
    assert service.listing("TEST")["latest"]["report_id"] == rid
    assert service.artifact(rid,"report.pdf").read_bytes() == b"new PDF"
    assert service.status(rid)["comparison_url"] is None
    assert service.artifact("historical","report.pdf").read_bytes() == b"archived PDF"
    assert json.loads((service.root/rid/"report-spec.json").read_text("utf8"))["headline"] == "짧은 제목"
    revised = service.reedit(rid)["report_id"]
    with service.connect() as db:
        next_row = dict(db.execute("SELECT * FROM reports WHERE id=?",(revised,)).fetchone())
    service._execute(next_row)
    assert len(calls)==3 and "짧은 제목" in calls[-1]
    assert service.listing("TEST")["latest"]["report_id"] == revised

    # A verified archived front page should survive a second-page typesetting retry.
    front = dict(headline="보관된 제목",edition="newspaper",article_audit={
        "semantic_verdict":{"supported":True,"table_supported":True}})
    (old/"report-spec.json").write_text(json.dumps(front),encoding="utf8")
    extra = dict(id="supp",title="계약",url="https://example.com/filing",published="2025-11-15",
                 text="선급금",locator="§2",topics=["customers"])
    (tmp_path/"123").mkdir()
    (tmp_path/"123"/"research-supplement.json").write_text(json.dumps([extra]),encoding="utf8")
    new_id = service.reedit("historical")["report_id"]
    assert new_id not in (rid,revised) and service.reedit("historical")["report_id"]==new_id
    coverage.clear()
    page_edits = []
    def compact(approved,revision):
        page_edits.append(revision)
        assert len(approved["sections"])==4
        return dict(approved,audit=dict(approved["audit"],print_edit={"test":True}))
    monkeypatch.setattr("report_coverage.compact_coverage",compact)
    def fit_second(article,folder):
        assert article["headline"]==front["headline"]
        if not page_edits:
            raise NewspaperOverflow("2면 두 줄 초과",2)
        render(article,folder)
    monkeypatch.setattr("newspaper_render.render_newspaper",fit_second)
    with service.connect() as db:
        row = dict(db.execute("SELECT * FROM reports WHERE id=?",(new_id,)).fetchone())
    service._execute(row)
    new = service.root/new_id
    assert len(calls)==3 and len(coverage)==1 and len(page_edits)==1 and "두 줄" in page_edits[0]
    edition = json.loads((new/"report-spec.json").read_text("utf8"))
    assert edition["page_count"]==2 and len(edition["page2"]["sections"])==4 and "audit" not in edition["page2"]
    audit = json.loads((new/"research-audit.json").read_text("utf8"))["coverage_audit"]
    assert audit["calls"]==1 and audit["print_edit"]=={"test":True}
    assert json.loads((old/"evidence.json").read_text("utf8"))==evidence
    assert json.loads((new/"evidence.json").read_text("utf8"))["coverage_sources"]==[extra]


def test_same_inputs_can_be_republished_without_replacing_or_duplicating_jobs(tmp_path,monkeypatch):
    service=jobs.ReportService(tmp_path,tmp_path)
    service.initialize()
    monkeypatch.setattr("report_evidence.fingerprint",lambda *args:"identical")
    item={"ticker":"TEST","cik":"123"}
    day="2025-11-19"
    first=service.submit(item,day)["report_id"]
    service._update(first,state="ready")
    assert service.submit(item,day)["report_id"]==first
    with ThreadPoolExecutor(3) as pool:
        issued=list(pool.map(lambda _:service.submit(item,day,regenerate_from=first)["report_id"],range(3)))
    second=issued[0]
    assert set(issued)=={second} and second!=first
    service._update(second,state="running",phase="review",stage="원문 대조")
    listing=service.listing("TEST")
    assert listing["active"]["phase"]=="review" and listing["latest"]["report_id"]==first
    service._update(second,state="failed")
    assert service.listing("TEST")["failed"]["report_id"]==second
    assert service.submit(item,day,regenerate_from=first)["report_id"]==second
    service._update(second,state="limited")
    assert [j["report_id"] for j in service.listing("TEST")["history"]]==[second,first]
    third=service.submit(item,day,regenerate_from=second)["report_id"]
    assert third not in (first,second)
    with pytest.raises(ValueError):
        service.submit({**item,"ticker":"OTHER"},day,regenerate_from=first)


def test_only_independently_supported_evidence_survives(monkeypatch):
    quote = "Our contracted backlog was 44 GW."
    src = dict(id="filing",title="10-Q",text=quote,published="2025-10-30")
    e = dict(as_of="2025-11-19",sources=[src],business="solar modules")
    candidate = dict(claim="잔고 확인",quote=quote,source_id="filing")
    monkeypatch.setattr(researchers,"run_agent",lambda *a,**k:{"A10":{"findings":[candidate,dict(candidate,quote="unsupported")],
        "observations":[dict(metric="backlog_gw",value=440,unit="GW",source_id="filing",quote=quote)]}})
    work = researchers.investigate({"ticker":"TEST"},e,"industry",("A10",))
    assert len(work["A10"]["findings"])==1
    monkeypatch.setattr(researchers,"run_agent",lambda *a,**k:{"accepted":["1"],"rejected":{"2":"44와 440 불일치"}})
    verified, rejected = researchers.review(work,e)
    assert verified["A10"]["findings"][0]["verified"]
    assert not verified["A10"]["observations"] and rejected["A10"]


def test_repeated_excerpts_keep_each_filings_identity_and_empty_lanes_skip_model(monkeypatch):
    quote = "The backlog was 44 GW."
    sources = [dict(id=key, title=title, published=day, section="Backlog", text=quote)
               for key, title, day in [("old","10-K","2025-02-03"), ("new","10-Q","2025-05-01")]]
    item, evidence = {"ticker":"TEST"}, {"as_of":"2025-05-15","sources":sources}
    def agent(role, prompt, live):
        excerpts = json.loads(prompt.splitlines()[-1])["원문"]
        assert prompt.count(quote) == 1
        assert excerpts[0]["text"] == quote
        assert excerpts[1] == dict(id="new", title="10-Q", published="2025-05-01", section="Backlog", same_text_as="old")
        return {"A10":{"findings":[dict(claim="수주잔고 확인", source_id="new", quote=quote)]}}
    monkeypatch.setattr(researchers,"run_agent",agent)
    result = researchers.investigate(item,evidence,"industry",("A10",))
    assert result["A10"]["findings"][0]["source_id"] == "new"
    evidence["sources"] = [dict(sources[0],text="  ")]
    monkeypatch.setattr(researchers,"run_agent",lambda *a,**kw: pytest.fail("원문 없는 유료 호출"))
    gaps = researchers.investigate(item,evidence,"industry",("A10","A11"))
    assert all(gaps[role]["gaps"] and not gaps[role]["findings"] for role in ("A10","A11"))


def test_missing_frozen_sources_does_not_schedule_identical_research(tmp_path,monkeypatch):
    from newspaper_editor import InsufficientEvidence
    service = jobs.ReportService(tmp_path,tmp_path)
    service.initialize()
    monkeypatch.setattr("report_evidence.fingerprint",lambda *args:"empty")
    request = service.submit(dict(ticker="TEST",cik="123"),"2025-11-19")
    def no_sources(_):
        raise InsufficientEvidence("기준일까지 확인된 기업 공시가 없습니다.")
    monkeypatch.setattr(service,"_graph",no_sources)
    monkeypatch.setattr(jobs,"_logged_in",lambda:True)
    with service.connect() as db:
        row = dict(db.execute("SELECT * FROM reports WHERE id=?",(request["report_id"],)).fetchone())
    service._execute(row)
    job = service.status(request["report_id"])
    assert job["state"] == "failed" and job["stage"] == "근거 자료 부족" and job["pdf_url"] is None
