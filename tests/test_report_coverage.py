import gzip
import json
from datetime import datetime, timezone

import report_coverage as coverage
import pytest


def fixture():
    return {"as_of": "2026-12-02", "cutoff":"2026-12-02T21:00:00+00:00", "filings": [], "sources": []}


def test_print_edit_preserves_approved_sources_and_validates_every_original_row(monkeypatch):
    section=dict(title="증설",body="공장은 2028년에 완공될 예정이라고 밝혔다.",
                 columns=["항목","내용"],rows=[["준공 시점","회사가 밝힌 준공 예정 시점은 2028년이다."]],
                 sources=[{"title":"원문","url":"https://example.org/filing"}])
    original=dict(sections=[section],audit={"beats":{"expansion":{"approved":["공시"]}}})
    item={"ids":[1,2],"label":"","text":"2028년 준공 예정이다."}
    items=[item]
    decision={"accepted":[[True]],"problems":[]}
    def edit(role,task,live):
        return {"sections":[{"items":items}]} if role.startswith("A25") else decision
    monkeypatch.setattr(coverage,"run_agent",edit)
    result=coverage.compact_coverage(original,"약 3줄 초과")
    assert result["sections"]==[dict(title="증설",body=item["text"],sources=section["sources"])]
    assert result["audit"]["beats"]==original["audit"]["beats"]
    assert result["audit"]["print_edit"]["original_rows_by_edited_row"]==[[[1,2]]]
    assert original["sections"][0]["rows"] and "print_edit" not in original["audit"]
    item["ids"]=[1]
    with pytest.raises(ValueError,match="누락"):
        coverage.compact_coverage(original,"약 3줄 초과")
    item["ids"]=[1,2]
    decision.update(accepted=[[False]],problems=["확정으로 의미 변경"])
    with pytest.raises(ValueError,match="분량이 줄지"):
        coverage.compact_coverage(original,"약 3줄 초과")
    item["ids"]=[1]
    items.append({"ids":[2],"label":"준공","text":"2028년 확정"})
    decision["accepted"]=[[True,False]]
    restored=coverage.compact_coverage(original,"약 2줄 초과")
    assert restored["sections"][0]["body"]==item["text"]
    assert restored["sections"][0]["rows"]==section["rows"]


def evidence_row(beat, number, text):
    return dict(id=f"r{number}", title="모회사 분기보고서", topics=[beat], url="https://example.org/filing",
                published="2026-11-12", locator=f"Note {number}", text=text)


def test_close_filter_drops_late_same_day_and_undated_sources():
    sample = fixture()
    row = evidence_row("dilution", 1, "The company has issued warrants to its shareholders.")
    sample["coverage_sources"] = [
        {**row, "published":"2026-12-02", "accepted_at":"2026-12-02T21:00:01Z"},
        {**row, "published":"2026-12-02"}, {**row, "published":"2026-12-03"}, {**row, "published":""},
        {**row, "published":"2026-12-02", "accepted_at":"2026-12-02T20:59:59Z", "locator":"eligible"}]
    cards, _ = coverage._excerpts({}, sample, None, None)
    assert [c["locator"] for c in cards["dilution"].values()] == ["eligible"]
    assert not cards["competition"]


def test_supplement_full_filing_table_and_amendment_survive(tmp_path, monkeypatch):
    cik = "100"
    def record(n, form, day):
        acc = f"0000000100-26-{n:06d}"
        return dict(accession=acc, form=form, date=day, url="https://www.sec.gov/Archives/edgar/data/100/"
                    +acc.replace("-","")+"/filing.htm", items="1.01" if form == "8-K" else "")
    filings = [record(1,"10-K","2026-02-10"), record(2,"10-Q","2026-11-01"),
               record(3,"10-Q/A","2026-11-02"),record(4,"8-K","2026-11-15")]
    data, runtime = tmp_path/"data", tmp_path/"runtime"
    folder = data.parent/".cache"/"filing-research"/"texts"
    folder.mkdir(parents=True)
    for row in filings:
        blocks = (["Awards outstanding at beginning of period", "Restricted stock units (in thousands)",
                   "Unvested at September 30, 2026   125"] if row["form"] == "10-Q" else
                  ["On November 13 we entered into a supply agreement with Example Customer."])
        (folder/(row["accession"]+".json.gz")).write_bytes(gzip.compress(json.dumps(blocks).encode()))
    sample = fixture()
    sample.update(filings=filings, coverage_sources=[evidence_row("competition",1,"Public trading statistics.")])
    cards, examined = coverage._excerpts({"cik":cik}, sample, data, runtime)
    assert {r["form"] for r in examined} == {"10-K","10-Q","10-Q/A","8-K"}
    assert any("125" in row["text"] and "in thousands" in row["text"] for row in cards["dilution"].values())
    assert any(row["title"]=="8-K" and "Example Customer" in row["text"] for row in cards["customers"].values())


def test_false_or_partially_unbacked_quotations_are_not_published():
    quote = "Unit shipments held a 20% share of the specified market."
    cards = {"com1": {"text":quote}}
    row = {"label":"점유율","text":"출하량 기준 점유율 20%.", "proof":[{"id":"com1","quote":quote}]}
    name="루멘텀(Lumentum Operations LLC)"
    assert coverage._claims([{**row,"label":name}], cards)[0]["label"]==name
    assert not coverage._claims([{**row,"text":"출하량 기준 점유율 25%."}], cards)
    assert not coverage._claims([{**row,"proof":row["proof"]+[{"id":"com1","quote":"a fabricated source quotation."}]}], cards)
    assert not coverage._claims([{**row,"proof":[{"id":"com2","quote":quote}]}], cards)


def test_referenced_older_customer_contract_supplies_original_terms(tmp_path,monkeypatch):
    filings=[]
    for n in range(1,8):
        acc=f"0000000100-26-{n:06d}"
        filings.append(dict(accession=acc,form="8-K",date=f"2026-11-{n:02d}",items="1.01",
                            url=f"https://www.sec.gov/Archives/edgar/data/100/{acc.replace('-','')}/filing.htm"))
    named=filings[0]
    assert named not in coverage._selected(filings)
    quote="The purchase price was $25 million."
    row={**evidence_row("customers",1,"검토한 장기 공급계약"),"url":named["url"],"quote":quote}
    sample={**fixture(),"filings":filings,"coverage_sources":[row]}
    monkeypatch.setattr(coverage,"_market_sources",lambda *a:[])
    monkeypatch.setattr(coverage,"_load_document",lambda r,*a: (["Aster signed a supply agreement.",quote],[]) if r==named else ([],[]))
    packet,examined=coverage._excerpts({"cik":"100"},sample,tmp_path,tmp_path)
    assert any(r["url"]==named["url"] and r["available"] for r in examined)
    assert any("Aster" in r.get("original_context","") and quote in r["original_context"] for r in packet["customers"].values())


def test_actual_workflow_calls_separate_auditor_and_groups_sources(monkeypatch,tmp_path):
    sample = fixture()
    q1 = "The first named customer agreed to purchase actual inventory."
    q2 = "The second customer retained a right of cancellation."
    sample["coverage_sources"] = [evidence_row("customers",1,q1), evidence_row("customers",2,q2)]
    packet, _ = coverage._excerpts({},sample,None,None)
    ids = {c["text"]:k for k,c in packet["customers"].items()}
    claims = [{"text":"첫 고객이 재고 매입에 합의했다.", "proof":[{"id":ids[q1],"quote":q1}]},
              {"label":"둘째 고객","text":"둘째 고객에게는 취소권이 있다.", "proof":[{"id":ids[q2],"quote":q2}]}]
    calls = []
    def answer(role, task, live):
        calls.append(role)
        assert not live
        if role.startswith("수주"):
            return {"claims":claims}
        assert "심층면 편집장" in role and "독립" in role
        return {"sections":{"customers":{"claims":claims}}}
    monkeypatch.setattr(coverage, "run_agent", answer)
    item = {"ticker":"DEMO"}
    original, edited = tmp_path/"original", tmp_path/"edited"
    result = coverage.prepare_coverage(item, sample, checkpoint_dir=original)
    assert len(calls) == 2
    assert coverage.prepare_coverage(item, sample, checkpoint_dir=edited, prior_dir=original) == result
    assert len(calls) == 3 and "독립" in calls[-1]
    assert (edited/"topic-customers.json").read_bytes() == (original/"topic-customers.json").read_bytes()
    sample["coverage_sources"][0]["locator"] = "Amended note"
    coverage.prepare_coverage(item, sample, checkpoint_dir=edited, prior_dir=original)
    assert len(calls) == 5 and calls[-2:] == calls[:2]
    assert len(result["sections"]) == 4
    customer = result["sections"][-1]
    assert customer["body"] == "첫 고객이 재고 매입에 합의했다."
    assert customer["rows"] == [["둘째 고객","둘째 고객에게는 취소권이 있다."]]
    assert len(customer["sources"]) == 1
    assert len(result["audit"]["beats"]["customers"]["sources"]) == 2
    assert "자회사가 없다" not in result["sections"][1]["body"]


def test_market_original_requires_a_dated_page_and_verbatim_quote(tmp_path, monkeypatch):
    import market_data
    close = datetime(2026,12,2,21,tzinfo=timezone.utc)
    quote = "Demo held a 31% share of domestic unit shipments in 2025."
    url = "https://www.semi.org/market-original"
    monkeypatch.setattr(coverage, "run_agent", lambda *args,**kwargs:{"sources":[{"url":url,"quote":quote}]})
    monkeypatch.setattr(market_data, "_get", lambda src:b"<html><body>Demo revised its estimate.</body></html>")
    assert coverage._market_sources({"cik":"123","name":"Demo"},close,tmp_path) == []
    html = f'<html><head><meta property="article:published_time" content="2026-11-02"></head><body>{quote}</body></html>'
    monkeypatch.setattr(market_data, "_get", lambda src:html.encode())
    assert coverage._market_sources({"cik":"123","name":"Demo"},close,tmp_path)[0]["text"] == quote
    assert not coverage._publisher_url("https://www.semi.org.attacker.invalid/data")
    intraday = html.replace("2026-11-02", "2026-12-02T20:40:00Z")
    monkeypatch.setattr(market_data, "_get", lambda src:intraday.encode())
    early = coverage._market_sources({"cik":"777","name":"Demo"}, close, tmp_path)
    assert early[0]["accepted_at"] == "2026-12-02T20:40:00Z"
    assert coverage._eligible(early[0], close)
    monkeypatch.setattr(market_data, "_get", lambda src:intraday.replace("20:40", "21:10").encode())
    assert not coverage._market_sources({"cik":"778","name":"Demo"},close,tmp_path)


def test_supplemental_transcription_keeps_original_and_research_note_distinct():
    sample = fixture()
    quote = "The closed public offering consisted of common shares."
    note = "회사가 해당 거래에서 보통주를 발행했다."
    sample["coverage_sources"] = [{**evidence_row("dilution", 1, note+" 원문 발췌 · "+quote), "quote":quote}]
    cards, _ = coverage._excerpts({},sample,None,None)
    card = next(iter(cards["dilution"]))
    def receipt(text):
        return coverage._proofs({"proof":[{"id":card,"quote":text}]}, cards["dilution"])[0]
    assert receipt(quote)["kind"] == "원문 발췌"
    assert "한국어 전사" in receipt(note)["kind"]


def _named_deals():
    sample = fixture()
    customers = ("Argent", "Cobalt", "Quartz")
    for i, company in enumerate(customers):
        text = f"We entered into a supply agreement with {company} for delivery of commercial substrates."
        source = evidence_row("customers", i+1, text)
        source.update(url=f"https://example.org/filing/{i}", title="8-K")
        source.pop("topics")
        sample["sources"].append(source)
    packet, _ = coverage._excerpts({},sample,None,None)
    cards = packet["customers"]
    claims = []
    for company in customers:
        key = next(k for k,c in cards.items() if company in c["text"])
        claims.append({"label":company, "text":company+"와 상업용 기판 공급계약을 체결했다.",
                       "proof":[{"id":key, "quote":cards[key]["text"]}]})
    assert set(coverage._candidates("customers",cards)) == {p["proof"][0]["id"] for p in claims}
    return sample, claims, cards


def test_partial_repair_preserves_good_rows_and_accepts_original_indices(monkeypatch):
    sample, claims, cards = _named_deals()
    calls = []
    def agent(role, task, live):
        calls.append(role)
        if role.startswith("수주") and "교정" not in role:
            return {"claims":[claims[0],{**claims[1],"proof":[{"id":"cus2","quote":"not in cited source"}]}]}
        if role.startswith("수주"):
            assert "uncovered_source_ids" in task and "failed_rows" in task
            return {"claims":claims[1:]}
        if "편집장" in role:
            return {"sections":{"customers":{"approved_indices":[1,2],"claims":[{**claims[2],"proof":[]}]}}}
        assert "독립" in role and "교정" in role
        return {"approved_indices":[3]}
    monkeypatch.setattr(coverage,"run_agent",agent)
    result = coverage.prepare_coverage({"ticker":"DEMO"},sample)
    approved = result["audit"]["beats"]["customers"]["approved"]
    assert [r["text"] for r in approved] == [r["text"] for r in claims]
    assert all(r["proof"][0]["quote"] == claims[i]["proof"][0]["quote"] for i,r in enumerate(approved))
    assert len(calls) == 4
    assert result["audit"]["beats"]["customers"]["exclusions"] == {}


def test_missing_named_deal_requires_a_specific_audited_reason(monkeypatch):
    import pytest
    sample, claims, cards = _named_deals()
    combined = {**claims[0],"label":"","text":"복수 고객과 공급 물량에 합의했다.",
                "proof":[r["proof"][0] for r in claims]}
    assert not coverage._covered("customers", [combined], cards, list(cards))
    def lost(role, task, live):
        if "편집장" in role:
            return {"sections":{"customers":{"approved_indices":[1]}}}
        return {"claims":[combined]} if role.startswith("수주") else {"claims":[]}
    monkeypatch.setattr(coverage,"run_agent",lost)
    with pytest.raises(RuntimeError,match="주요 공시"):
        coverage.prepare_coverage({"ticker":"DEMO"},sample)

    termination = "The parties terminated the customer contract with Quartz on October 21."
    update = evidence_row("customers",8,termination)
    update.update(url="https://example.org/termination", title="8-K")
    sample["sources"].append(update)
    packet, _ = coverage._excerpts({},sample,None,None)
    cards = packet["customers"]
    for row in claims:
        proof = row["proof"][0]
        proof["id"] = next(k for k,c in cards.items() if c["text"]==proof["quote"])
    termination_id = next(k for k,c in cards.items() if c["text"]==termination)
    def adjudicated(role, task, live):
        if role.startswith("수주"):
            return {"claims":claims[:2]}
        return {"sections":{"customers":{"approved_indices":[1,2],"excluded_sources":[{
            "id":claims[2]["proof"][0]["id"], "code":"superseded","reason":"후속 공시가 Quartz와의 동일 거래를 해지한 것으로 확인했다.",
            "proof":[{"id":termination_id,"quote":termination}]}]}}}
    monkeypatch.setattr(coverage,"run_agent",adjudicated)
    result = coverage.prepare_coverage({"ticker":"DEMO"},sample)
    assert result["audit"]["beats"]["customers"]["exclusions"][claims[2]["proof"][0]["id"]]["code"]=="superseded"
def test_specialist_draft_resumes_only_for_identical_source_cards(tmp_path,monkeypatch):
    import report_coverage as coverage
    calls=[]
    def task(beat,cards,brief):
        calls.append(cards)
        return [dict(text=brief)]
    monkeypatch.setattr(coverage,"_write_topic",task)
    for cards in ({"q":"first"},{"q":"first"},{"q":"revised"}):
        assert coverage._topic_draft("dilution",cards,"copy",tmp_path)==[dict(text="copy")]
    assert calls==[{"q":"first"},{"q":"revised"}]

