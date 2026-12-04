import json
from datetime import date, timedelta

import pytest
import consensus as c
import market_data as m


def source(provider,value,currency="USD",end=None):
    url=f"https://example.test/{provider}"
    r=c.row(2027,"annual",end,currency,provider,url)
    c.add(r,"revenue",value,"매출 평균")
    return r


def test_independent_sales_numbers_and_different_currencies_are_traceable():
    primary=source("FactSet",75e6,end="2027-12-31")
    second=source("Yahoo",174.56e6,end="2027-12-31")
    second["metric_counts"]["revenue"]=1
    second["ranges"]["revenue"]={"low":174.56e6,"high":174.56e6}
    r,=c.merge([[primary],[second]])
    check=r["metric_comparisons"]["revenue"]
    assert r["revenue"]==75e6 and check["status"]=="divergent" and check["difference_pct"]==132.75
    a,b=check["observations"]; assert a["selected"] and not b["selected"] and b["analysts"]==1 and b["high"]==174.56e6
    assert b["source"]==second["source"] and b["asof"]==second["asof"] and "metric_comparisons" not in primary
    for alt,status in [(dict(second,currency="EUR"),"different_currency"),(dict(second,period_end="2027-06-30"),"different_period")]:
        compare=c.merge([[primary],[alt]])[0]["metric_comparisons"]["revenue"]
        assert compare["status"]==status and "difference_pct" not in compare
    assert "metric_comparisons" not in c.merge([[primary],[source("Yahoo",76e6)]])[0]


def test_scale_conflict_needs_corroborated_units_and_absent_tables_are_reference_only(tmp_path):
    a=source("FactSet",1.010e9,end="2027-06-30")
    b=source("Yahoo",1.570e12);b["source_status"]="table_absent"
    assert c.merge([[b]])==[]
    raw=dict(schema=c.SCHEMA,ticker="CRESY",rows=[a],sources={"factset":[a],"yahoo":[b]},status="ready")
    path=tmp_path/"consensus"/"CRESY.json"
    m._write_json(path,raw)
    scan=c.audit(tmp_path,[dict(cik="1",ticker="CRESY",name="Cresud")])[0]
    assert scan["revenue_comparison_years"]==scan["revenue_withheld_years"]=="2027" and not scan["revenue_years"]
    r=c.snapshot(tmp_path,"CRESY")["rows"][0]
    assert "revenue" not in r and r["metric_comparisons"]["revenue"]["selection"]=="withheld"
    assert a["revenue"]==1.01e9 and b["revenue"]==1.57e12
    a["metric_currency_basis"]={"revenue":"연간 값이 동일 통화·기간의 개별 추정 셀과 일치"}
    f=dict(end="2026-06-30",source="https://www.sec.gov/example/20f.htm",currency="ARS",revenue=1.379363e12)
    merged,=c.merge([[a],[b]],lambda:f);check=merged["metric_comparisons"]["revenue"]
    assert merged["revenue"]==1.010e9 and check["status"]=="unit_unverified" and check["selection"]=="primary"
    assert check["filing_reference"]==f and check["observations"][1]["value"]==1.570e12
    assert check["observations"][1]["currency"]=="USD" and "마지막 관측값" in check["observations"][1]["status"]
    b["asof"]=(date.today()-timedelta(days=36)).isoformat()
    assert "metric_comparisons" not in c._evidence(raw,"CRESY",date.today())["rows"][0]


def test_same_calendar_year_fiscal_ends_cannot_overwrite_issuer_fiscal_period():
    body="""<title>CHRN</title><h2>Estimates* in USD</h2><div><div>
    <table><tr><th></th><th>2027</th></tr><tr><td>Revenue</td><td>325</td></tr></table>Average Estimates in Million</div></div>
    <table><tr><th></th><th>Current Year ending 05/31/27</th><th>Next Year ending 12/31/27</th></tr>
    <tr><td>Revenue Estimates</td></tr><tr><td>No. of Analysts</td><td>3</td><td>1</td></tr>
    <tr><td>Average Estimate</td><td>325 USD</td><td>-</td></tr></table>"""
    r,=c.factset(body,"CHRN","https://example.test")
    assert r["period_end"]=="2027-05-31" and r["metric_counts"]["revenue"]==3
    ambiguous,=c.factset(body.replace("<td>-</td>","<td>325 USD</td>"),"CHRN","https://example.test")
    assert ambiguous["period_end"] is None


def test_currency_per_yahoo_metric_requires_same_security_display_and_horizon():
    url="https://finance.yahoo.com/quote/ABC/analysis/"
    table="""<title>ABC</title><h3>Revenue Estimate</h3><table><tr><th>Currency in USD</th><th>Next Year (2027)</th></tr>
    <tr><td>Avg. Estimate</td><td>1.57T</td></tr></table>"""
    def page(symbol,formatted,end):
        slot=dict(period="+1y",endDate=end,revenueEstimate={"avg":{"fmt":formatted},"revenueCurrency":"ARS"})
        payload={"quoteSummary":{"result":[{"price":{"symbol":symbol},"earningsTrend":{"trend":[slot]}}]}}
        data=json.dumps({"body":json.dumps(payload)})
        return table+f'<script type="application/json" data-url="https://query1.finance.yahoo.com/v10/finance/quoteSummary/ABC">{data}</script>'
    r,=c.yahoo(page("ABC","1.57T","2027-06-30"),"ABC",url)
    assert (r["currency"],r["period_end"],r["revenue"])==("ARS","2027-06-30",1.57e12)
    assert r["display_currencies"]["revenue"]=="USD"
    for args in [("XYZ","1.57T","2027-06-30"),("ABC","1.75T","2027-06-30"),("ABC","1.57T","2028-06-30")]:
        r,=c.yahoo(page(*args),"ABC",url)
        assert r["currency"]=="USD" and r["period_end"] is None


def test_reviewed_cresy_observation_cannot_be_reselected_from_a_single_source_archive():
    observed=date(2026,12,3);url="https://finance.yahoo.com/quote/CRESY/analysis/"
    r=c.row(2027,"annual",None,"USD","Yahoo Finance",url)
    r["asof"]=observed.isoformat();c.add(r,"revenue",1.57e12,"Yahoo 평균 매출");c.add(r,"eps",2.5,"Yahoo 평균 EPS")
    raw=dict(schema=c.SCHEMA,ticker="CRESY",rows=[r],sources={"yahoo":[r]})
    for snapshot in (raw,{**raw,"sources":{}}):
        out,=c._evidence(snapshot,"CRESY",observed,m.BASE,"1034957")["rows"]
        assert out.get("revenue") is None and out["eps"]==2.5
        check=out["metric_comparisons"]["revenue"]
        assert check["selection"]=="withheld" and check["observations"][0]["value"]==1.57e12
        assert check["observations"][0]["evidence_source"].endswith("cresud_20f.htm")
    changed=dict(r,revenue=1.59e12)
    assert c._guard_reviewed_revenues(m.BASE,"CRESY",observed,[changed])[0]["revenue"]==1.59e12
    assert r["revenue"]==1.57e12
