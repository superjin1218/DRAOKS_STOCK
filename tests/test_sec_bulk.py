import json
import zipfile

import pytest

from financial_snapshot import historical, reported_results, valuation_facts
from market_data import load_company
from sec_bulk import IssuerIdentityError,snapshot_path,verify_companyfacts
from tools.collect_sec_bulk import collect,open_archive


def test_bulk_facts_reach_chart_with_and_without_prices_and_reject_a_different_issuer(tmp_path):
    data=tmp_path/"data"
    archive=tmp_path/"companyfacts.zip"
    obs=dict(start="2026-01-01",end="2026-03-31",filed="2026-05-01",val=20,
             form="10-Q",accn="0000000001-26-000010")
    facts={"cik":1,"facts":{"us-gaap":{"Revenues":{"units":{"USD":[obs]}}}}}
    with zipfile.ZipFile(archive,"w") as writer:
        for cik,payload in [(1,facts),(2,{"cik":2,"facts":{}}),(3,facts)]:
            writer.writestr(f"CIK{cik:010d}.json",json.dumps(payload))
    assert collect((data,archive,"1"))["status"]=="standard_flow"
    assert collect((data,archive,"2"))["status"]=="no_supported_facts"
    assert collect((data,archive,"4"))["status"]=="absent_from_sec_bulk"
    with pytest.raises(ValueError):
        collect((data,archive,"3"))
    assert not snapshot_path(data,"3").exists()
    observations,meta=valuation_facts("1",data)
    assert observations[0]["value"]=="20" and meta["last_filed"]=="2026-05-01"
    hmeta={}
    assert historical("ABC","1",data,{},hmeta)[-1]["revenue"]==20
    assert hmeta["financials_through"]=="2026-03-31"
    for prices in ({"history":[]},{"history":[{"date":"2026-06-02","close":4}]}):
        company=load_company("ABC","1",data,prices=prices)
        assert company["fundamentals"][-1]["revenue"]==20 and company["metadata"]["financials_through"]=="2026-03-31"
    open_archive(archive).close()
    open_archive.cache_clear()


def test_missing_response_cik_requires_exact_issuer_and_every_filing_identity():
    facts={"entityName":"Example Corp.","facts":{"us-gaap":{"Revenues":{"units":{"USD":[{"accn":"a"},{"accn":"b"}]}}}}}
    sub={"cik":"0000123","name":"Example Corp.","filings":{"recent":{"accessionNumber":["a","b","c"]}}}
    verify_companyfacts(facts,"123",sub)
    for wrong in (dict(sub,cik=99),dict(sub,name="Example Inc."),dict(sub,filings={"recent":{"accessionNumber":["b"]}})):
        with pytest.raises(IssuerIdentityError):
            verify_companyfacts(facts,"123",wrong)
    with pytest.raises(IssuerIdentityError):
        verify_companyfacts(dict(facts,cik=99),"123",sub)


def test_annual_and_half_year_results_show_reported_amounts_filings_and_currency(tmp_path):
    from market_data import FACT_FIELDS,_write_csv
    base=dict(metric="revenue",start="2025-01-01",end="2025-12-31",filed="2026-04-01",value=203,currency="EUR",priority=0,
              source="https://www.sec.gov/Archives/annual.htm")
    half=dict(base,start="2026-01-01",end="2026-06-30",filed="2026-08-01",value=101,
              source="https://www.sec.gov/Archives/half.htm")
    amended=dict(half,value=103,filed="2026-08-12",source="https://www.sec.gov/Archives/amendment.htm")
    _write_csv(tmp_path/"42"/"facts.csv",FACT_FIELDS,[base,half,amended])
    for prices in ({"history":[]},{"history":[{"date":"2026-08-14","close":5}]}):
        company=load_company("ISS","42",tmp_path,prices=prices)
        assert not company["fundamentals"]
        reports=company["reported_results"]
        assert [(r["frequency"],r["value"],r["currency"]) for r in reports]==[("반기",103,"EUR"),("연간",203,"EUR")]
        assert reports[0]["source"]==amended["source"] and reports[0]["start"]=="2026-01-01"
    spot=dict(base,metric="cash",start="",value=70)
    assert reported_results([spot])[0]["frequency"]=="기준일"


def test_company_page_distinguishes_source_absence_from_pending_and_finds_regulatory_bank_facts(tmp_path):
    from market_data import _write_csv
    status=[dict(cik="1",status="absent_from_sec_bulk"),dict(cik="2",status="no_supported_facts")]
    _write_csv(tmp_path/"sec_companyfacts"/"coverage.csv",list(status[0]),status)
    for key,expected in (("1","absent_from_sec_bulk"),("2","no_supported_facts"),("3","pending")):
        availability=load_company("ISS",key,tmp_path,prices={})["financial_availability"]
        assert availability["status"]==expected and f"CIK={key}&" in availability["source"]
    bank=dict(ticker="BANK",period="2026-09-30",assets_usd_thousands="2",source="https://api.fdic.gov/banks/financials")
    _write_csv(tmp_path/"fdic_bank_review.csv",list(bank),[bank])
    result=load_company("BANK","",tmp_path,prices={})
    assert result["financial_availability"]["status"]=="fdic" and result["reported_results"][0]["value"]==2000
