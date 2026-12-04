import math
from datetime import date,timedelta

import pytest

import forecast
import guidance
import market_data as market
import shareholder


def fact(m,s,e,value,filed="2024-02-14",source="https://www.sec.gov/example"):
    return dict(metric=m,start=s,end=e,filed=filed,currency="USD",value=value,source=source,priority=0)


def test_report_cutoff_keeps_original_filing_and_last_traded_close(tmp_path):
    original=fact("revenue","2023-01-01","2023-12-31",85)
    restated={**original,"filed":"2025-02-14","value":90}
    market._write_csv(tmp_path/"1"/"facts.csv",market.FACT_FIELDS,[original,restated])
    financials,records,unit=forecast._records("1",tmp_path,None,"2024-02-24")
    assert float(records["revenue","2023-01-01","2023-12-31"]["value"])==85
    market.import_prices("ABC",b"Date,Close\n2024-02-23,10\n2024-02-26,13",tmp_path)
    sunday=forecast._market("ABC","1",tmp_path,financials,unit,as_of="2024-02-25")
    assert (sunday["price_date"],sunday["price"])==("2024-02-23",10)
    bars=[dict(date="2024-02-23",close=10,adj_close=10,volume=10),dict(date="2024-02-26",close=13,adj_close=13,volume=10)]
    market._store_prices("ABC",bars,{"splits":{"2024-02-26":2},"split_data_from":"2024-02-23"},tmp_path,full=True)
    assert forecast._market("ABC","1",tmp_path,financials,unit,as_of="2024-02-25")["price"]==20
    assert forecast._market("ABC","1",tmp_path,financials,unit,as_of="2024-03-20")["price"] is None


def test_distribution_asof_common_cash_and_nonpositive(tmp_path):
    year=[fact(k,"2023-01-01","2023-12-31",v) for k,v in
          (("cash_div_common",10),("cash_buybacks",20),("cash_issuance",60),("cash_income",50))]
    # The revised earnings and payouts were first filed on the price day.
    year += [dict(r,filed="2024-03-28",value=0) for r in year]
    market._write_csv(tmp_path/"1"/"shareholder_facts.csv",shareholder.FIELDS,year)
    price=dict(dividends=[dict(date="2023-11-15",amount=1,currency="USD"),dict(date="2024-02-15",amount=2,currency="USD")],
               dividend_from="2022-01-01",dividend_through="2024-12-31")
    fund=[dict(date="2024-03-31",currency="USD",price_date="2024-03-28",market_cap=150,quarter_close=60),
          dict(date="2024-06-30",currency="USD",price_date="2024-06-28",market_cap=150,quarter_close=60)]
    a,b=shareholder.profile("ABC","1",tmp_path,price,fund)["quarterly"]
    assert a["gross_payout_ratio"]==60 and a["net_payout_yield"]==-20 and a["dividend_yield"]==5
    assert a["dividends_paid"] is None and a["company_dividends_paid"] is None
    assert a["ttm_filed"]=="2024-02-14" and b["gross_payout_ratio"] is None
    assert "0" in b["metric_status"]["gross_payout_ratio"]
    assert fund[0]["net_payout_yield"]==-20


def test_common_dividend_rollforward_and_equivalents():
    rows=[fact("dividend_payable","","2022-12-31",4),fact("dividend_payable","","2023-12-31",2),
          fact("cash_div_all","2023-01-01","2023-12-31",12),fact("cash_div_declared_common","2023-01-01","2023-12-31",10)]
    assert any(r["metric"]=="cash_div_common" and r["value"]==12 for r in shareholder.reconcile(rows,"1"))
    assert not any(r["metric"]=="cash_div_common" for r in shareholder.reconcile(rows,"320193"))
    rows[1]["value"]=3
    assert not any(r["metric"]=="cash_div_common" for r in shareholder.reconcile(rows,"1"))


def test_events_true_zero_only_for_observed_dates(tmp_path):
    base=dict(meta=dict(symbol="ABC",currency="USD",firstTradeDate=1672531200,regularMarketTime=1703980800),timestamp=[1672531200])
    saved=shareholder.store_events("ABC",tmp_path,{"chart":{"result":[base]}},"2010-01-01","2024-01-01")
    assert saved["dividend_from"]=="2023-01-01" and saved["dividends"]==[]
    base["meta"]["firstTradeDate"]=-630720000
    assert shareholder.store_events("ABC",tmp_path,{"chart":{"result":[base]}},"2010-01-01","2024-01-01")["dividend_from"]=="2023-01-01"
    qs=[dict(date=d,currency="USD",market_cap=None,quarter_close=10,price_date=d) for d in ("2022-12-31","2023-03-31","2023-12-31")]
    p=shareholder.profile("ABC","",tmp_path,{},qs)["quarterly"]
    assert p[0]["dps"] is None and p[1]["dps"]==0 and p[2]["dividend_yield"]==0


def test_external_consensus_never_fills_unpublished_years(tmp_path):
    import consensus
    facts=[]
    for year,rev in ((2023,100),(2024,120),(2025,150)):
        for metric,v in (("revenue",rev),("operating_income",rev/5)):
            facts.append(fact(metric,f"{year}-01-01",f"{year}-12-31",v,filed=f"{year+1}-02-10"))
    facts += [fact("revenue","2025-01-01","2025-03-31",25),fact("revenue","2026-01-01","2026-03-31",50)]
    market._write_csv(tmp_path/"1"/"facts.csv",market.FACT_FIELDS,facts)
    from fiscal_periods import FIELDS
    market._write_csv(tmp_path/"1"/"annual_filings.csv",FIELDS,[dict(cik="1",accession=f"0000000001-{y%100:02}-000001",
        end=f"{y}-12-31",filed=f"{y+1}-02-10",fy=y,precision="day") for y in (2023,2024,2025)])
    detail=[dict(date="2026-03-31",currency="USD")]
    groups=[dict(name="A",pct=50),dict(name="B",pct=50)]
    result=forecast.profile("ABC","1",tmp_path,detail,groups)
    assert result["base_year"]==2025 and result["guidance"]==[] and result["consensus"]==[]
    assert "scenarios" not in result and "assumptions" not in result
    estimate=dict(year=2027,frequency="annual",period_end="2027-12-31",currency="USD",source="https://example.test/analysts",
              metric_sources={k:"https://example.test/analysts" for k in ("revenue","operating_income","net_income","eps_gaap","bvps")},
              asof=date.today().isoformat(),revenue=900,operating_income=102,net_income=71,eps_gaap=4,bvps=10)
    stale=(date.today()-timedelta(days=36)).isoformat()
    market._write_json(tmp_path/"consensus"/"ABC.json",dict(schema=consensus.SCHEMA,ticker="ABC",rows=[estimate,dict(estimate,year=2025),
        dict(estimate,year=2028,asof=stale),dict(estimate,year=2029,asof=None),dict(estimate,year=2028,period_end="2025-12-31")]))
    result=forecast.profile("ABC","1",tmp_path,detail,groups)
    assert [r["year"] for r in result["consensus"]]==[2027]
    assert result["consensus"][0]["net_income"]==71 and result["consensus"][0]["forward_per"] is None


def test_forward_multiples_use_forecast_period_units_and_reporting_basis():
    m=dict(price=44,market_cap=220,price_date="2026-02-06",fx={"EUR":{"rate":1.1}},ordinary_shares_per_quote=1)
    r=dict(currency="EUR",eps_gaap=4,eps=5,revenue=200,bvps=10,source="https://example.test/research")
    annual=forecast._valuation(r,m,True)
    assert annual["forward_per"]==pytest.approx(10) and annual["forward_per_adjusted"]==pytest.approx(8)
    assert annual["forward_psr"]==pytest.approx(1) and annual["forward_pbr"]==pytest.approx(4)
    quarterly=forecast._valuation(r,m,False)
    assert quarterly["forward_per"] is None and quarterly["forward_psr"] is None
    assert forecast._valuation(dict(r,eps_gaap=-1),m,True)["forward_per"] is None
    adr=dict(m,security_kind="ADR",ordinary_shares_per_quote=None)
    assert forecast._valuation(dict(r,currency="USD"),adr,True)["forward_per"] is None
    qualified=dict(r,net_income=27,net_income_common=20,metric_sources={"net_income_common":"https://example.test/filing"})
    fallback=forecast._valuation(qualified,adr,True)
    assert fallback["forward_per"]==pytest.approx(10) and fallback["metric_sources"]["forward_per"]=="https://example.test/filing"
    assert forecast._valuation(dict(qualified,net_income_common=None),adr,True)["forward_per"] is None
    assert forecast._valuation(dict(qualified,eps_gaap=-1),adr,True)["forward_per"] is None
    assert forecast._valuation(qualified,adr,False)["forward_per"] is None
    stale=forecast._valuation(dict(r,asof="2026-02-01"),dict(m,split_dates=["2026-02-03"]),True)
    assert stale["forward_per"] is None and stale["forward_pbr"] is None and stale["forward_psr"]==pytest.approx(1)


def test_true_year_ends_exclude_interim_rolling_income_and_old_predecessor():
    def rows(start,end,metrics,accession):
        return {(m,start,end):fact(m,start,end,10,source=f"https://www.sec.gov/Archives/edgar/data/1/{accession}/report.htm") for m in metrics}
    import fiscal_periods as fp
    records=rows("2025-01-01","2025-12-31",("revenue","net_income"),"000000000100000001")
    records.update(rows("2025-04-01","2026-03-31",("net_income",),"000000000100000002"))
    header=dict(cik="1",accession="0000000001-00-000001",end="2025-12-31",filed="2026-02-01",fy=2025,precision="day")
    years=forecast._annual(records,"USD",{"2025-12-31":2025},[],[header])
    assert [(r["year"],r["date"]) for r in years]==[(2025,"2025-12-31")]
    series=[dict(start="2021-07-01",date="2022-06-30",revenue=100),dict(start="2022-01-01",date="2022-12-31",net_income=5),
            dict(start="2022-07-01",date="2023-06-30",revenue=110)]
    assert [r["date"] for r in fp.select(series,{"2022-12-31":2022,"2023-06-30":2023},"1")]==["2022-06-30","2023-06-30"]


def test_provider_period_without_filing_link_does_not_claim_issuer_fiscal_year():
    from fiscal_periods import identify
    row=dict(year=2027,period_end=None,frequency="annual")
    identify(row,[],[]); assert row["fiscal_year"] is None and "FY" not in row["period_label"]
    quarter=dict(year=2027,period_end="2027-01-31",frequency="quarter",period_basis="제공처의 결산월 · 해당 월말로 표시")
    identify(quarter,[],[]); assert quarter["period_label"]=="2027-01 종료 분기" and quarter["fiscal_year"] is None
    annual=[dict(date="2026-03-31",fiscal_year=2025)]
    issuer=dict(year=2027,period_end="2027-03-31",frequency="annual")
    identify(issuer,annual,[]);assert issuer["fiscal_year"]==2026 and issuer["year"]==2027


def test_filed_period_excludes_old_forecasts_even_when_financial_values_unavailable(tmp_path):
    import consensus
    from fiscal_periods import FIELDS
    market._write_csv(tmp_path/"1"/"annual_filings.csv",FIELDS,[dict(cik="1",accession="001",end="2026-08-28",
        filed="2026-10-20",fy=2026,precision="day")])
    source="https://example.test/estimates"
    row=dict(frequency="quarter",year=2026,period_end="2026-08-31",period_basis="제공처의 결산월 · 해당 월말로 표시",
        revenue=100,asof=date.today().isoformat(),currency="USD",source=source,metric_sources={"revenue":source})
    market._write_json(tmp_path/"consensus"/"ABC.json",dict(schema=consensus.SCHEMA,ticker="ABC",rows=[
        row,dict(row,frequency="annual"),dict(row,period_end="2026-11-30")]))
    result=forecast.profile("ABC","1",tmp_path,[])
    assert result["actuals"]==[] and result["consensus"]==[]
    assert [r["period_label"] for r in result["quarterly_consensus"]]==["2026-11 종료 분기"]


def test_usd_research_on_eur_statements_preserves_source_units_and_past_fx():
    row=dict(asof="2026-12-03",currency="USD",revenue=110,operating_income=22)
    forecast._chart_units(row,"EUR",[dict(date="2026-12-02",usd_per_eur="1.1"),dict(date="2026-12-04",usd_per_eur="99")],None)
    assert row["revenue"]==110 and row["chart_values"]["revenue"]==pytest.approx(100)
    assert row["chart_currency"]=="EUR" and row["chart_fx"]["date"]=="2026-12-02"
    forecast._chart_units(row,"EUR",[],None)
    assert row["chart_values"]=={} and row["revenue"]==110


def test_guidance_period_and_forward_qualifier():
    raw=b"<p>For the fourth quarter of fiscal 2027, ABC expects revenue to be approximately $17 billion, plus or minus 3%.</p><p>Revenue for the prior period was $15 billion.</p><p>For Q4 2027, our segment expects revenue of $30 million.</p>"
    rows=guidance.parse_release(raw,"2026-11-17","https://www.sec.gov/x")
    assert len(rows)==1 and rows[0]["low"]==pytest.approx(16.49e9) and rows[0]["fiscal_year"]==2027
    assert rows[0]["frequency"]=="quarter" and rows[0]["scope"]=="company"
