import json
import pytest

import newspaper_editor as editor
from fslr_case import CUTOFF, case_evidence, case_model
from report_methods import build_model


def draft():
    def paragraph(text, *cards):
        return {"text":text, "cards":list(cards)}
    return {
        "headline":paragraph("장비 판매가 수금으로 이어질 때","P1"),
        "lead":paragraph("이 회사는 고객의 생산에 필요한 장비를 납품한다. 인도 시점과 대금이 실제로 들어오는 날 사이에 차이가 있다.","P1"),
        "paragraphs":[paragraph("공시한 매출은 1억 달러다. 고객에게 장비를 인도하면서 매출을 인식했다.","P1"),
                      paragraph("대금을 나중에 받으면 판매 실적과 영업활동으로 벌어들인 현금 사이에 간격이 생긴다. 수금 일정을 살펴야 하는 이유다.","P1"),
                      paragraph("다음 공시에서 매출채권 회수가 늦어지면 현금 전환이 순조롭다는 판단을 다시 살펴야 한다.","P1")],
        "table_id":"P1"}


def packet(*_):
    url = "https://www.sec.gov/Archives/actual"
    cards = {"P1":{"text":"공시 매출 100백만 달러. 제조 장비를 고객에게 인도하며 판매하고 매출채권을 회수한다.","sources":[url]}}
    tables = {"P1":{"title":"판매 실적","columns":["지표","값"],"rows":[["매출","100백만 달러"]]}}
    return cards, tables, {url:{"title":"분기 공시","url":url}}, []


def test_oauth_writer_revises_numeric_error_and_reader_links_are_source_locked(monkeypatch):
    calls = []
    def run(role, task, live, timeout):
        calls.append((role,task,live))
        if "독립" in role:
            data = json.loads(task.split("\n",1)[1])
            assert data["evidence"] == {"P1":packet()[0]["P1"]["text"]}
            assert all(p["cards"] == ["P1"] for p in data["article"])
            assert task.count(data["evidence"]["P1"]) == 1
            return {"supported":True,"problems":[]}
        result = draft()
        if len(calls)==1:
            result["paragraphs"][0]["text"]="공시한 매출은 999백만 달러다."
        return result
    monkeypatch.setattr(editor,"_packet",packet)
    monkeypatch.setattr(editor,"run_agent",run)
    out = editor.prepare_article({"ticker":"EX","name":"장비사"},{"as_of":CUTOFF},{},{},[],[],revision="제목 한 줄")
    assert len(calls)==3 and all(live is False for _,_,live in calls)
    assert "999000000" in calls[1][1] and "제목 한 줄" in calls[1][1]
    assert "리포트 1면 기업 분석 기사" in calls[0][1]
    assert out["table"]["rows"]==[["매출","100백만 달러"]] and "999" not in str(out["paragraphs"])
    assert out["sources"]==[{"title":"분기 공시","url":"https://www.sec.gov/Archives/actual"}]
    assert out["edition"]=="newspaper" and "pages" not in out
    assert out["publication_checks"]==[] and out["article_audit"]["paragraphs"][0]["cards"]==["P1"]


def test_exact_korean_money_and_loss_language():
    assert editor.MILLIONS.sub(editor._money_words,"546.1백만 달러")== "5억 4,610만 달러"
    assert editor.MILLIONS.sub(editor._money_words,"−91.9백만 달러")== "−9,190만 달러"
    assert editor._numbers("9,190만 달러 적자")==editor._numbers("−91.9백만 달러")
    assert editor._numbers("5억4,610만 달러")==editor._numbers("546.1백만 달러")
    assert editor._headline_figures("44기가와트 계약") == editor._headline_figures("44.0 GW")


def test_per_unit_and_money_scale_require_scope():
    scope="표는 단일 분기 연결 실적이며 금액은 백만 USD다.\n분기말 / 매출 / 영업이익 / 순이익 / 이익률\n2026-09-30 / 1,197.1 / 74.7 / 118.3 / 8.1"
    support=editor._support_numbers({"text":scope})
    assert {1_197_100_000,74_700_000,118_300_000} <= support
    assert {8_100_000,2_026_000_000,30_000_000}.isdisjoint(support)
    annual="아래 매출과 영업이익은 연간 보고 실적, 단위는 백만 USD다.\n결산일 / 연간 매출 / 영업이익 / 영업이익률\n2025-12-31 / 3,427.2 / -44.4 / -1.3%"
    support=editor._support_numbers({"text":annual})
    assert {44_400_000,3_427_200_000} <= support and 1_300_000 not in support
    simplify=lambda text,source:editor.PER_UNIT.sub(lambda m:editor._unit_one(m,source),text)
    assert "1" not in simplify("1W당 얼마","W당 공제") + simplify("1주당 얼마","주당이익")
    assert simplify("1W당 얼마","물량")=="1W당 얼마" and simplify("11W당 얼마","W당")=="11W당 얼마"


def test_year_ago_requires_prior_year_comparator():
    cards,tables,_,_=packet()
    cards["P1"]["text"]+=" 전년 동기 대비 21% 늘었다."
    d=draft()
    d["paragraphs"][0]["text"]="공시 매출은 1년 전보다 21% 늘었다."
    assert "21%" in editor._validate_draft(d,cards,tables,CUTOFF)[0][2]
    cards["P1"]["text"]=cards["P1"]["text"].replace("전년 동기 대비","")
    with pytest.raises(ValueError,match="근거 카드 P1"):
        editor._validate_draft(d,cards,tables,CUTOFF)


def test_report_cannot_relabel_a_historical_per_as_current():
    cards,tables,_,_=packet()
    cards["P1"]["text"]+=" 9월 30일 PER 1,309.27배. 현재 후행 PER 80.27배."
    valuation={"ticker":"AXTI","multiple":"80.27배"}
    d=draft()
    p=d["paragraphs"][0]
    p["text"]="AXTI의 현재 후행 PER는 1,309.27배다."
    with pytest.raises(ValueError,match="종가 기준 후행 PER"):
        editor._validate_draft(d,cards,tables,CUTOFF,valuation)
    p["text"]="9월 30일 PER는 1,309.27배였다. 현재 후행 PER는 80.27배다."
    assert editor._validate_draft(d,cards,tables,CUTOFF,valuation)[0][2]==p["text"]


def test_bank_table_requires_matching_approved_quarter_or_spot_and_suppresses_ambiguity():
    end="2026-09-30"
    period="2026-07-01/2026-09-30"
    url="https://www.sec.gov/filing"
    sentences=["NIM of 3.25% was up 4 basis points.", "Total earning assets255,2743,4105.30",
               "TBV per common share of $9.47.", "Adjusted NIM was 3.33%."]
    catalog={"q":{"url":url,"text":" ".join(sentences)}}
    def obs(metric,value,unit,quote,when=period):
        return dict(metric=metric,value=value,unit=unit,period=when,scope="company",
                    source_id="q",quote=quote,verified=True)
    nim=obs("nim",3.25,"%",sentences[0])
    assets=obs("avg_earning_assets",255274,"USD million",sentences[1])
    tbv=obs("tbv_per_common_share",9.47,"USD/share",sentences[2],end)
    groups={"A01":{"observations":[nim,assets,tbv,dict(tbv,value=9.48),dict(nim,scope="Midwest"),
                      dict(nim,period="2025-07-01/2025-09-30"), dict(nim,unit="bps")]},
            "A02":{"observations":[dict(nim,period=period.replace("/"," – ")),dict(assets,verified=False)]}}
    args=("banks","USD",end,groups,catalog,lambda s:s["url"])
    card,table=editor._sector_observations(*args)
    assert [r[2] for r in table["rows"]]==["3.25%","255,274 백만 USD","9.47 USD/주"]
    assert card["sources"]==[url] and all(r["source_id"]=="q" for r in card["receipts"])
    groups["A02"]["observations"].append(obs("nim",3.33,"%",sentences[3]))
    _,table=editor._sector_observations(*args)
    assert all(r[0]!="순이자마진" for r in table["rows"])


def test_bank_income_fallback_uses_matched_common_earnings_alone():
    url="https://www.sec.gov/filing"
    hist={"income_label":"보통주 귀속 순이익","quarters":[
        {"date":"2026-09-30","income":680e6,"revenue":2791e6,"sources":[url]}]}
    evidence={"facts":[dict(metric="income",priority="0",currency="USD",source=url,value=680e6,
                            start="2026-07-01",end="2026-09-30",filed="2026-10-29")]}
    args=(evidence,{url:{"url":url}},"USD",lambda s:s["url"])
    card,table=editor._bank_income(hist,*args)
    assert table["rows"]==[["2026-09-30","680.0"]] and "2791" not in str(card)
    assert editor._bank_income({**hist,"income_label":"지배기업 귀속 순이익"},*args)==(None,None)


def test_semantic_rejection_never_publishes(monkeypatch):
    monkeypatch.setattr(editor,"_packet",packet)
    monkeypatch.setattr(editor,"run_agent",lambda role,*a,**k:
                        {"supported":False,"problems":["공시 매출과 수금 혼동"]} if "독립" in role else draft())
    with pytest.raises(ValueError,match="공시 매출과 수금 혼동"):
        editor.prepare_article({"ticker":"EX"},{"as_of":CUTOFF},{},{},[],[])


def test_peer_review_patches_one_block_and_rechecks_entire_draft_with_valuation_limit(monkeypatch):
    c,t,s,checks=packet()
    c["L"]={"text":"현재 자료만으로는 주당가치의 범위를 제시하기 어렵다.","sources":[]}
    monkeypatch.setattr(editor,"_packet",lambda *_:(c,t,s,checks))
    initial=draft()
    revised={"text":"고객의 장비 인수 후 대금이 들어올 때까지 판매 시점과 수금 시점에는 차이가 생긴다.","cards":["P1"]}
    audits, writers=[],[]
    def run(role, task, live, timeout):
        if "독립" not in role:
            writers.append(role)
            return initial
        audits.append(task)
        if len(audits)==1:
            return {"supported":False,"problems":[{"index":3,"reason":"수금 구분","replacement":revised}]}
        return {"supported":True,"problems":[]}
    monkeypatch.setattr(editor,"run_agent",run)
    out=editor.prepare_article({"ticker":"EX"},{"as_of":CUTOFF},{},{},[],[])
    assert len(writers)==1 and len(audits)==2 and revised["text"] in audits[1]
    assert out["paragraphs"][:2]==[initial["paragraphs"][0]["text"],revised["text"]]
    assert out["lead"]==initial["lead"]["text"] and out["paragraphs"][-1].endswith(c["L"]["text"])
    assert out["article_audit"]["paragraphs"][-1]["cards"]==["P1","L"]


def test_absent_evidence_is_terminal_but_partial_evidence_can_be_brief(monkeypatch):
    item = {"ticker":"EX","name":"장비사"}
    empty = {"as_of":CUTOFF,"sources":[]}
    m = build_model(item,empty)
    def no_oauth(*a,**k):
        pytest.fail("원자료가 없는 기사는 OAuth를 호출하지 않아야 한다")
    monkeypatch.setattr(editor,"run_agent",no_oauth)
    with pytest.raises(editor.InsufficientEvidence):
        editor.prepare_article(item,empty,{},m,m["checks"],[])
    c,_,_,_=packet()
    c["L"]={"text":"주당가치 산출에 필요한 자료가 충분하지 않다.","sources":[]}
    d=draft()
    d["paragraphs"]=d["paragraphs"][-1:]
    d["table_id"]=""
    texts,used,t=editor._validate_draft(d,c,{},CUTOFF)
    assert len(texts)==3 and used==["P1"] and not t["rows"]


def test_cards_maintain_cutoff_and_suppress_conflicting_frozen_prices():
    fixture = case_evidence(CUTOFF)
    e = dict(as_of=CUTOFF,sources=fixture["sources"],case_model=case_model(CUTOFF,fixture),
             case_fixture=fixture,observations=fixture["facts"])
    item={"name":"First Solar","ticker":"FSLR"}
    model=build_model(item,e)
    cards, tables, sources, _=editor._packet(item,e,{},model,model["checks"],[])
    assert "0.37" in cards["P12"]["text"] and any("157.04" in str(t) for t in tables.values())
    assert set(sources)==set(u for c in cards.values() for u in c["sources"])
    # Keep dated filing facts available so the generic, withheld article has verifiable material.
    f={"A06":{"findings":[dict(claim="판매 계약의 총 물량과 거래 대가가 공시됐다.",
                    quote=e["sources"][0]["quote"],source_id="q3",verified=True)]}}
    cards,tables,_,_=editor._packet(item,e,f,model,[{"name":"대사","detail":"충돌","status":"fail"}],[])
    assert "157.04" not in str(cards)+str(tables) and "주당가치의 범위" in cards["L"]["text"]
