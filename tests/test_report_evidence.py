import csv
from datetime import date, datetime
import gzip
import json
import os

import pytest

import market_data
import report_evidence as evidence
import report_routes


DAY="2026-11-19"
CLOSE=datetime.fromisoformat(DAY+"T16:00:00-05:00")
ITEM=dict(ticker="TEST",cik="000123",name="Test modules")


def store_csv(path,rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def frozen(tmp_path,monkeypatch):
    monkeypatch.setattr(report_routes,"session_close",lambda _:CLOSE)
    monkeypatch.setattr(report_routes,"completed_session",lambda:date.fromisoformat(DAY))
    monkeypatch.setattr(market_data,"_get",lambda _: (_ for _ in ()).throw(OSError("offline")))
    data=tmp_path/"data"
    folder=tmp_path/".cache"/"filing-research"
    accs=[f"0000000123-26-{i:06d}" for i in range(1,5)]
    raw=dict(cik=123,filings={"recent":dict(accessionNumber=accs,form=["10-K","10-Q","10-Q/A","8-K"],
        filingDate=["2026-02-10",DAY,DAY,"2026-11-20"],
        acceptanceDateTime=["2026-02-10T19:30:00Z","2026-11-19T20:59:59Z","2026-11-19T21:00:01Z",
                            "2026-11-20T13:30:00Z"],
        primaryDocument=["annual.htm","interim.htm","after.htm","later.htm"],reportDate=["2025-12-31"]+["2026-09-30"]*3)})
    (folder/"submissions").mkdir(parents=True)
    (folder/"texts").mkdir()
    (folder/"submissions"/"123.json.gz").write_bytes(gzip.compress(json.dumps(raw).encode()))
    for acc in accs[:2]:
        blocks=["12. Contracts with Customers",
                "We manufacture solar modules for electric utilities. Our contracted backlog is 44.0 GW."]
        (folder/"texts"/f"{acc}.json.gz").write_bytes(gzip.compress(json.dumps(blocks).encode()))
    facts=[]
    for i,acc in enumerate(accs):
        url=f"https://www.sec.gov/Archives/edgar/data/123/{acc.replace('-','')}/{acc}-index.htm"
        facts.append(dict(metric="revenue",start="2025-01-01",end="2025-12-31",filed=raw["filings"]["recent"]["filingDate"][i],
                          currency="USD",priority=0,value=i+1,source=url))
    store_csv(data/"123"/"facts.csv",facts)
    store_csv(data/"prices"/"TEST.csv",[dict(date=DAY,close=25),dict(date="2026-11-20",close=28)])
    (data/"prices"/"TEST.json").write_text(json.dumps(dict(splits={"2026-11-20":2})),encoding="utf-8")
    return data,tmp_path/"runtime",facts


def test_normalized_earnings_name_keeps_original_common_share_basis():
    row=dict(metric="income",start="2026-07-01",end="2026-09-30",filed="2026-10-27",
             currency="USD",priority="0",value="680000000",
             source="https://www.sec.gov/Archives/edgar/data/49196/000004919626000090/0000049196-26-000090-index.htm")
    source,=evidence._financial_sources([row])
    assert "NetIncomeLossAvailableToCommonStockholdersBasic" in source["text"]
    assert "680000000 USD" in source["text"]


def test_asof_cutoff_sources_shares_and_cache_key(frozen):
    data,runtime,facts=frozen
    key=evidence.fingerprint(ITEM,DAY,data)
    frozen_input=evidence.collect_evidence(ITEM,DAY,data,runtime)
    assert evidence.default_as_of(data)==DAY
    assert [r["form"] for r in frozen_input["filings"]]==["10-Q","10-K"]
    assert {float(r["value"]) for r in frozen_input["facts"]}=={1,2}
    assert frozen_input["prices"]==[dict(date=DAY,close=50)]
    assert any("44.0 GW" in s["text"] and s["locator"] for s in frozen_input["sources"])
    assert frozen_input["note_inventory"][0]["notes"]==["12. Contracts with Customers"]
    assert "case_model" not in frozen_input
    assert frozen_input["gaps"]
    facts[-1]["value"]=1000000
    store_csv(data/"123"/"facts.csv",facts)
    assert evidence.fingerprint(ITEM,DAY,data)==key
    facts[1]["value"]=300
    store_csv(data/"123"/"facts.csv",facts)
    assert evidence.fingerprint(ITEM,DAY,data)!=key


def test_document_urls_and_timestamp_only_ties():
    acc="0000000123-26-000001"
    assert not evidence._canonical_document("https://example.com/injected.htm","123",acc)
    assert not evidence._doc_url("123",acc,"../secret.html")
    assert not evidence._allowed(DAY,"",CLOSE)
    assert not evidence._allowed(DAY,"2026-11-19T16:00:00",CLOSE)
    assert evidence._allowed(DAY,"2026-11-19T21:00:00Z",CLOSE)
    assert not evidence._allowed("2026-11-20","2026-11-20T20:00:00Z",CLOSE)


def test_supplement_is_frozen_at_close_and_changes_the_visible_fingerprint(frozen):
    data,runtime,_ = frozen
    path = data/"123"/"research-supplement.json"
    item = dict(id="customer",title="계약 갱신",url="https://example.com/contract",text="갱신 체결",
                published=DAY,locator="8-K §1",topics=["customers"])
    before = dict(item,accepted_at="2026-11-19T20:59:59Z")
    after = dict(item,id="future",accepted_at="2026-11-19T21:00:01Z")
    original = evidence.fingerprint(ITEM,DAY,data)
    path.write_text(json.dumps([after]),encoding="utf8")
    assert evidence.fingerprint(ITEM,DAY,data)==original
    path.write_text(json.dumps([before,after]),encoding="utf8")
    key = evidence.fingerprint(ITEM,DAY,data)
    assert key!=original
    snap = evidence.collect_evidence(ITEM,DAY,data,runtime)
    assert snap["coverage_sources"]==[before] and snap["input_fingerprint"]==key


def test_captures_sec_contract_but_does_not_follow_foreign_links(frozen,monkeypatch):
    _,runtime,_=frozen
    accession="0000000123-26-000001"
    root="https://www.sec.gov/Archives/edgar/data/123/"+accession.replace("-","")+"/"
    row='<tr><td>1</td><td>Loan agreement</td><td><a href="{}">document</a></td><td>EX-10.1</td></tr>'
    index=("<table class='tableFile'>"+row.format("loan.htm")+row.format("https://example.com/x.htm")+"</table>").encode()
    document=b"<html><body><p>The credit facility has variable interest rates and a final payment of $300 million.</p></body></html>"
    seen=[]
    def fetch(url):
        seen.append(url)
        return index if url.endswith("-index.htm") else document
    monkeypatch.setattr(market_data,"_get",fetch)
    rec=dict(accession=accession,form="10-K",date="2026-02-10",url=root+"annual.htm")
    got=evidence._contract_exhibits(rec,runtime)
    assert len(got)==1 and len(seen)==2
    assert got[0]["sources"][0]["url"]==root+"loan.htm"
    assert "300 million" in got[0]["sources"][0]["text"]
    assert evidence._contract_exhibits(rec,runtime)==got and len(seen)==2


def test_incremental_submissions_fetch_and_enqueue_alias(frozen,monkeypatch):
    data,runtime,_=frozen
    path=evidence._submissions_path(data,"123")
    os.utime(path,(CLOSE.timestamp()-60,)*2)
    raw=evidence._submissions(data,"123")
    sec=raw["filings"]["recent"]
    record={"form":"8-K","accessionNumber":"0000000123-26-000005","reportDate":DAY,
            "filingDate":DAY,"acceptanceDateTime":"2026-11-19T20:45:00Z","primaryDocument":"new8k.htm"}
    for k,column in sec.items():
        column.append(record[k])
    calls=[]
    def fetch(url):
        if url.startswith("https://data.sec.gov/submissions/"):
            calls.append(url)
            return json.dumps(raw).encode()
        raise OSError("document not cached")
    monkeypatch.setattr(market_data,"_get",fetch)
    original=evidence.fingerprint(ITEM,DAY,data)
    assert not calls
    result=evidence.collect_evidence(ITEM,DAY,data,runtime)
    assert len(calls)==1 and any(r["accession"]==record["accessionNumber"] for r in result["filings"])
    assert all(r["form"]!="10-Q/A" for r in result["filings"])
    assert result["input_fingerprint"]==evidence.fingerprint(ITEM,DAY,data)!=original
    assert not any("최신 제출목록 조회 실패" in gap for gap in result["gaps"])
    again=evidence.collect_evidence(ITEM,DAY,data,runtime)
    assert again["input_fingerprint"]==result["input_fingerprint"] and len(calls)==1


@pytest.mark.parametrize("response",[None,{"cik":999,"filings":{"recent":{}}}])
def test_stale_cache_preserved_and_historical_cutoff_skips_refresh(frozen,monkeypatch,response):
    data,runtime,_=frozen
    path=evidence._submissions_path(data,"123")
    os.utime(path,(CLOSE.timestamp()-60,)*2)
    previous=path.read_bytes()
    calls=[]
    def fetch(url):
        if url.startswith("https://data.sec.gov/submissions/"):
            calls.append(url)
            if response is not None:
                return json.dumps(response).encode()
        raise OSError("offline")
    monkeypatch.setattr(market_data,"_get",fetch)
    original=evidence.fingerprint(ITEM,DAY,data)
    result=evidence.collect_evidence(ITEM,DAY,data,runtime)
    assert len(calls)==1 and path.read_bytes()==previous and result["filings"]
    assert any("신규 공시의 누락 여부 미확인" in gap for gap in result["gaps"])
    assert original==result["input_fingerprint"]==evidence.fingerprint(ITEM,DAY,data)
    monkeypatch.setattr(report_routes,"completed_session",lambda:date(2026,12,3))
    historical=evidence.collect_evidence(ITEM,DAY,data,runtime)
    assert not any("최신 제출목록 조회 실패" in gap for gap in historical["gaps"])
    assert len(calls)==1 and path.read_bytes()==previous
