import csv
import sqlite3
from datetime import date,datetime,timedelta,timezone

import classification_review
import industry_roles
import operating_markets as markets
from industry_analysis import unique_peer_issuers
from tools.classify_filing_passages import accepted
from tools.review_listed_businesses import FIELDS,inspect
from market_data import _write_csv


def test_current_filing_receipts_replace_stale_missing_business_review(tmp_path):
    day=(date.today()-timedelta(days=14)).isoformat()
    (tmp_path/"operating_review.csv").write_text("ticker,cik,state,documents\nA,123,source_unavailable,0\nB,456,source_unavailable,0\n",encoding="utf-8")
    with sqlite3.connect(tmp_path/"filing_research.sqlite3") as db:
        db.execute("CREATE TABLE filings(accession,cik,filed,form,url,status)")
        db.executemany("INSERT INTO filings VALUES(?,?,?,?,?,?)",[("a","123",day,"10-K","https://source/a","reviewed"),("b","456",day,"8-K","https://source/b","reviewed")])
        db.execute("CREATE VIEW filing_evidence AS SELECT 'a' AS accession,'business_description' AS category,'https://source/a' AS source_url,'We operate a group of manufacturing and distribution businesses.' AS quote")
    a,b=(classification_review.notes(tmp_path)[k] for k in ("123","456"))
    assert a["state"]=="reviewed_unresolved" and a["excerpt_date"]==day and a["documents"]==1
    assert b["state"]=="source_unavailable" and b["source"]=="https://source/b" and b["documents"]==1


def test_operating_action_is_the_issuers_own():
    cases=[
        ("We manufacture low voltage power cables for industrial customers.","IND.GRID.CABLE"),
        ("We originate commercial and industrial loans to businesses.","FIN.BANK.LEND.CI"),
        ("We operate a fleet of dry bulk vessels in the Atlantic.","IND.LOG.BULK"),
    ]
    for sentence,code in cases:assert code in markets.match(sentence)
    for sentence,code in [
        ("Our products are widely used across industries as sportswear and outerwear accessories.","CONS.GOODS.APPAREL"),
        ("We offer integrated well testing services across the exploration and development phases of oil and gas wells.","ENER.EXP.CRUDE"),
        ("We provide food services to operators of hotels and resorts.","CONS.HOSP.HOTEL"),
        ("We operate tanker vessels, while it owned container vessels through August 2020.","IND.LOG.CONT"),
        ("We are providing software for manufacturers of power cables.","IND.GRID.CABLE"),
        ("We provide support to customers who originate residential mortgage loans.","FIN.BANK.MTG.ORIG")]:
        assert code not in markets.match(sentence)
    found,ended=inspect(["We discontinued our power cables business and sold its manufacturing operations."],True)
    assert not found and "IND.GRID.CABLE" in ended
    assert not markets.exits("We sold a portion of our power cables business during the quarter.")
    assert not markets.exits("The Company sold oil and natural gas products through a single reportable segment.")
    assert not markets.exits("We sold $189 million of residential mortgage loans from our portfolio.")
    assert not markets.exits("The Company completed the sale of certain insurance brokerage assets including the agency business.")
    assert not markets.exits("The Company discontinued the Bank’s nationwide residential mortgage loan production operations.")
    assert "MEDIA.GAME.PUBLISH" in markets.exits("The Company sold its entire video game publishing business.")


def test_evidence_status_and_snapshot_retirement(tmp_path):
    row=dict(ticker="AAA",cik="123",code="IND.GRID.CABLE",stage="제품 제조",detail="전력 케이블 제조",
             date="2024-01-02",source="https://www.sec.gov/Archives/edgar/data/123/000000012324000001/test.htm",
             quote="We manufacture power cables.",scope="segment")
    p=tmp_path/"operating_roles.csv"
    def save(rows):
        with p.open("w",encoding="utf-8",newline="") as f:
            w=csv.DictWriter(f,FIELDS);w.writeheader();w.writerows(rows)
        classification_review.record_history(tmp_path)
    save([row])
    with classification_review.ledger(tmp_path) as archive:archive.execute("UPDATE snapshots SET observed='2024-01-02'")
    archive.close()
    save([])
    assert not industry_roles.by_issuer(tmp_path)
    assert classification_review.history(tmp_path,"123",(date.today()-timedelta(days=1)).isoformat())[0]["source"]==row["source"]
    assert not classification_review.history(tmp_path,"123",date.today().isoformat())
    assert classification_review.status(row,row)["state"]=="verified"
    assert classification_review.status(row,None,{"state":"reviewed_unresolved","reason":"근거 부족"})["state"]=="reviewed_unresolved"
    assert classification_review.status(row,None)["state"]=="source_unavailable"


def test_source_bound_agent_cannot_invent_an_excerpt():
    quote="We manufacture precision industrial power cables and deliver them to distributors."
    batch=[("123","Example",[dict(source="https://example.com/filing",date="2026-01-01",quote=quote)])]
    labels={"IND.GRID.CABLE":"전력 케이블 제조"}
    row=["123",0,quote,"IND.GRID.CABLE","전력 케이블 제조","Power cable manufacturing","manufacture"]
    assert accepted(batch,{"rows":[row]},labels)["123"][0]["quote"]==quote
    row[2]="We operate gold mines in Nevada."
    assert not accepted(batch,{"rows":[row]},labels)


def test_changed_business_reaches_report_only_after_publication(tmp_path):
    from report_evidence import _offering_sources
    row=dict(ticker="AAA",cik="123",code="MEDIA.GAME.PUBLISH",date="2025-03-03",
             source="https://www.sec.gov/Archives/edgar/data/123/abc/report.htm",
             quote="The Company sold its entire video game publishing business.",detail="게임 퍼블리싱")
    _write_csv(tmp_path/"operating_exits.csv",row,[row])
    assert not _offering_sources(tmp_path,"123",datetime(2025,3,2,21,tzinfo=timezone.utc))
    sources=_offering_sources(tmp_path,"123",datetime(2025,3,5,21,tzinfo=timezone.utc))
    assert [(r["section"],r["url"],r["text"]) for r in sources]==[("사업 매각·종료",row["source"],row["quote"])]
    deal=dict(ticker="AAA",cik="123",status="combination_agreed",event_date="2025-03-04",
              event_source=row["source"],event_quote="On March 3 the company entered into a business combination agreement.")
    _write_csv(tmp_path/"shell_review.csv",deal,[deal])
    event=classification_review.business_changes(tmp_path,"123")[0]
    assert event["detail"]=="합병 본계약 체결" and event["code"]=="" and event["quote"]==deal["event_quote"]


def test_airline_market_links_to_travel_profile(tmp_path):
    import indicators
    row={"code":"IND.LOG.PABC","name_en":"Scheduled passenger air transport"}
    _write_csv(tmp_path/"codex_reviewed_taxonomy.csv",row,[row])
    assert indicators.exposure_groups("AAA",tmp_path,[dict(row,source="issuer",label="정기 여객 운항")])==[("travel","정기 여객 운항","issuer")]


def test_directory_hides_merged_definitions_and_preserves_referenced_codes(tmp_path):
    import research,sqlite3
    db=sqlite3.connect(":memory:");db.row_factory=sqlite3.Row
    db.executescript("CREATE TABLE rg_taxonomy(code TEXT); CREATE TABLE rg_market(code TEXT); CREATE TABLE rg_peer(code TEXT);")
    old,new,referenced=("IND.P"+c*12 for c in "ABC")
    db.executemany("INSERT INTO rg_taxonomy VALUES(?)",[(old,),(new,),(referenced,),("IND",)])
    db.execute("INSERT INTO rg_peer VALUES(?)",(referenced,))
    _write_csv(tmp_path/"codex_reviewed_taxonomy.csv",["code"],[{"code":new}])
    assert {r["code"] for r in research.active_taxonomy_rows(db,tmp_path)}=={new,referenced,"IND"}
    db.close()


def test_peer_group_counts_issuer_once_and_requires_same_clinical_stage():
    roster=[dict(ticker="SKHY",cik="2120882")]
    aliases=[dict(ticker="000660.KS",local_ticker="SKHY",cik="2120882")]
    def peer(t,m):return dict(ticker=t,name="SK hynix",metrics=m,metric_dates={},metric_sources={})
    peers=[peer("SKHY",{"per":20}),peer("000660.KS",{"annual_operating_margin":44})]
    result=unique_peer_issuers(peers,roster,aliases,"unused")
    assert len(result)==1 and result[0]["ticker"]=="SKHY" and result[0]["metrics"]=={"per":20,"annual_operating_margin":44}
    assert not unique_peer_issuers(peers,roster,aliases,"2120882")
    assert not industry_roles.eligible_clinical("HEALTH.DRUG.MOD.GENE",[],[])
    a=dict(code="HEALTH.DRUG.ONC.AML",stage="Phase 2 공시",scope="project")
    assert industry_roles.stage_key(a)!=industry_roles.stage_key({**a,"stage":"Phase 3 공시"})
    assert industry_roles.stage_key({**a,"stage":"후보·프로그램 공시"}) is None
    stream=dict(code="IND.GRID.CABLE",scope="segment")
    assert industry_roles.stage_key(dict(stream,stage="제품 유통"))!=industry_roles.stage_key(dict(stream,stage="제품 제조"))
