from copy import deepcopy

import fslr_case
from fslr_case import CUTOFF, case_evidence, case_model
from report_editor import build_spec
from report_methods import build_model
from newspaper_editor import _estimate_note


def test_consensus_compares_source_currency_and_respects_report_cutoff():
    item={"ticker":"TEST","name":"Test"}
    first={"provider":"Provider A","value":125000000,"currency":"EUR","source":"https://a.test/sales",
           "asof":CUTOFF,"selected":False}
    second=dict(first,provider="Provider B",source="https://b.test/sales",currency="USD",value=200000000)
    check={"reason":"추정 통화 확인 중","selection":"withheld","observations":[first,second]}
    row={"year":2027,"provider":"Provider A","asof":CUTOFF,"revenue":None,"currency":"USD",
         "metric_sources":{"revenue":first["source"]},"metric_comparisons":{"revenue":check}}
    e={"as_of":CUTOFF,"sources":[],"facts":[],"consensus":[row]}
    model=build_model(item,e)
    spec=build_spec(item,e,{},model,model["checks"],[])
    printed=spec["pages"][10]
    assert all(v in str(printed["rows"]) for v in ("보류 Provider A 125,000,000 EUR","보류 Provider B 200,000,000 USD"))
    detail=next(p for p in spec["audit_trail"] if p["title"]=="예상 매출의 제공처별 원값")
    assert detail["rows"][1][3:]==[CUTOFF,"보류","추정 통화 확인 중"]
    assert {s["url"] for s in detail["sources"]}=={first["source"],second["source"]}
    note,sources=_estimate_note(e)
    assert "125,000,000 EUR" in note and "200,000,000 USD" in note and "추정 통화 확인 중" in note
    assert {s["url"] for s in sources}=={first["source"],second["source"]}
    second["asof"]="2100-01-01"
    older=build_spec(item,e,{},model,model["checks"],[])
    assert second["source"] not in str(older) and "200,000,000 USD" not in str(older)
    assert _estimate_note(e)==("",[])


def frozen_case():
    fixture = case_evidence(CUTOFF)
    return dict(as_of=CUTOFF, sources=fixture["sources"], case_fixture=fixture,
                observations=deepcopy(fixture["facts"]), case_model=case_model(CUTOFF, fixture))


def test_generic_editor_requires_audited_dated_passages():
    item = {"ticker":"COST", "name":"Costco Wholesale"}
    text = "We increased membership fees for US customers during the period."
    sources = [{"id":"s1","title":"비용 안내","url":"https://www.sec.gov/filing1","published":"2026-11-01","text":text},
               {"id":"s2","title":"후속 공시","url":"https://www.sec.gov/filing2","published":"2026-11-21","text":text}]
    e = dict(as_of=CUTOFF,cutoff=CUTOFF+"T16:00:00-05:00",sources=sources,facts=[])
    model = build_model(item,e)
    approved = dict(claim="회원 수수료가 인상됐다.",quote=text,source_id="s1",verified=True)
    investigations = {"A06":{"findings":[approved,dict(approved,claim="미승인",verified=False),
                                        dict(approved,claim="이후공시",source_id="s2"),
                                        dict(approved,claim="발췌불일치",quote="Unaudited estimate.")]}}
    spec = build_spec(item,e,investigations,model,model["checks"],[])
    assert len(spec["pages"]) == 14 and "회원 수수료가 인상됐다." in str(spec["pages"])
    assert all(text not in str(spec) for text in ("미승인","이후공시","발췌불일치"))
    assert not spec["comparison"]
    for p in spec["pages"]+spec["audit_trail"]:
        assert all(len(r)==len(p["columns"]) for r in p["rows"])


def test_sample_audit_failure_suppresses_case_prices():
    item = {"ticker":"FSLR","name":"First Solar"}
    e = frozen_case()
    model = build_model(item,e)
    spec = build_spec(item,e,{},model,model["checks"],[])
    assert spec["comparison"] and len(spec["pages"])==14
    assert "157.04" in str(spec["pages"]) and any(len(p["rows"])==11 for p in spec["audit_trail"])
    blocked = build_spec(item,e,{},model,[dict(name="검산",status="fail",detail="불일치")],[])
    assert not blocked["comparison"] and "157.04" not in str(blocked) and "264.65" not in str(blocked)
    assert "보류" in blocked["pages"][11]["body"][-1]


def test_sample_print_uses_verified_full_claim_once_per_lane():
    item = {"name":"First Solar","ticker":"FSLR"}
    e = frozen_case()
    for s in e["sources"]:
        s["text"] = s["quote"]
    m = build_model(item,e)
    q = e["sources"][0]
    def finding(claim):
        return dict(claim=claim,quote=q["quote"],source_id=q["id"],verified=True)
    inv = {"A10":{"findings":[finding("계약에 서명한 판매량을 실제 인도분과 분리했다.")]},
           "A15":{"findings":[finding("이익에 인식한 제조공제의 회수에는 시간이 걸린다.")]},
           "A20":{"findings":[finding("지연 중인 고객 인도가 수주 예상의 반증 조건이다.")]},
           "A06":{"findings":[finding("같은 조사 묶음의 다른 해석은 웹에서 확인한다.")]}}
    spec = build_spec(item,e,inv,m,m["checks"],[])
    notes = [(i+1,b) for i,p in enumerate(spec["pages"]) for b in p["body"] if b.startswith("Codex 원문 검토")]
    assert [i for i,_ in notes] == [5,8,13]
    assert "같은 조사 묶음" in str(spec["audit_trail"]) and "같은 조사 묶음" not in str(spec["pages"])
    assert all(any(s.get("quote")==q["quote"] for s in spec["pages"][i-1]["sources"]) for i,_ in notes)
    inv["A20"]["findings"] = [finding("매우 긴 확인 내용 " * 45)]
    spec = build_spec(item,e,inv,m,m["checks"],[])
    assert "매우 긴 확인" not in str(spec["pages"]) and "매우 긴 확인" in str(spec["audit_trail"])


def test_frozen_case_uses_job_snapshot_and_rejects_conflicting_material_input(monkeypatch):
    item = {"name":"First Solar","ticker":"FSLR"}
    e = frozen_case()
    model = build_model(item,e)
    legacy = {k:v for k,v in e.items() if k!="case_fixture"}
    assert build_spec(item,legacy,{},model,model["checks"],[])["comparison"]
    # The persisted job can be published after the on-disk archive is replaced.
    monkeypatch.setattr(fslr_case,"SOURCE",fslr_case.SOURCE.with_name("unavailable.json"))
    assert build_spec(item,e,{},model,model["checks"],[])["comparison"]
    e["observations"]["backlog"]["value"] = 100
    failed = build_spec(item,e,{},model,model["checks"],[])
    assert not failed["comparison"] and "157.04" not in str(failed)
    assert failed["publication_checks"][0]["status"]=="fail"
    e["observations"]["backlog"]["value"] = 44
    e["case_model"]["valuation"]["base"] = 200
    failed = build_spec(item,e,{},model,model["checks"],[])
    assert not failed["comparison"] and "157.04" not in str(failed)


def test_full_consensus_kept_in_reader_appendix_without_changing_page_count():
    item = {"ticker":"COST","name":"Costco Wholesale"}
    e = dict(as_of=CUTOFF, sources=[], consensus=[{
        "provider":"추정 제공기관", "year":2027,"currency":"USD","revenue":3e9,
        "operating_income":.3e9, "net_income":.25e9, "per":10.2, "asof":"2026-11-18",
        "metric_sources":{"revenue":"https://example.org/forecast","per":"https://example.org/eps"}}])
    model = build_model(item,e)
    spec = build_spec(item,e,{},model,model["checks"],[])
    assert len(spec["pages"]) == 14 and "애널리스트" in str(spec["pages"][5])
    consensus = next(p for p in spec["audit_trail"] if p["title"]=="애널리스트 컨센서스")
    assert consensus["rows"] == [["FY2027","USD","3,000.0","300.0","250.0","10.20"]]
    assert len(consensus["sources"]) == 2


def test_generic_quarter_shock_is_scoped_and_missing_links_stay_missing():
    item={"ticker":"COST","name":"Costco Wholesale"}
    e={"as_of":CUTOFF,"sources":[{"id":"q","url":"https://www.sec.gov/filing","published":"2026-10-22","title":"10-Q"}]}
    m=build_model(item,e)
    missing=build_spec(item,e,{},m,m["checks"],[])
    assert "산출을 보류" in str(missing["pages"][9]["body"]) and "분기 전망 기간" in str(missing["pages"][9]["body"])
    m["sector_projection"]={"driver":"객단가 ±1%","status":"conditional","applied_periods":["FY2026 Q4"],"missing":[]}
    for k,p in m["scenarios"].items():
        p["quarters"]=[dict(period="FY2026 Q4",sector_sensitivity=dict(observation_period="2026Q3",sources=["q"],
                              revenue_change=1e6 if k=="bull" else 0,net_income_change=None,value_per_share_change=None))]
    s=build_spec(item,e,{},m,m["checks"],[])
    impact=s["pages"][12]
    assert impact["rows"][-1]==["낙관","2026Q3","1.00","미확인","미확인"]
    assert any(source["url"].endswith("/filing") for source in impact["sources"])
    full=next(p for p in s["audit_trail"] if p["title"]=="업종 변수의 분기별 영향")
    assert "연결 범위" in full["headline"] and full["rows"][-1][-1]=="주당가치 계산 보류"
