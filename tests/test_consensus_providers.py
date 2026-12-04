from datetime import date, timedelta
import time
import pytest
import requests

import consensus as c
import market_data


def test_factset_financial_totals_and_per_share_units_are_distinct():
    body="""<title>ABC stock</title><h2>Estimates* in USD</h2><div><div>
    <table><tr><th></th><th>2027</th><th>2028</th></tr>
    <tr><td>Revenue</td><td>2,454</td><td>-</td></tr>
    <tr><td>EBIT</td><td>408</td><td>0</td></tr>
    <tr><td>Net Profit</td><td>-31</td><td>-</td></tr>
    <tr><td>Net Income Available to Common Shareholders</td><td>-39</td><td>-</td></tr>
    <tr><td>EPS (GAAP)</td><td>-0.82</td><td>-</td></tr>
    <tr><td>EPS</td><td>4.56</td><td>-</td></tr>
    <tr><td>Book Value per Share</td><td>10.99</td><td>-</td></tr></table>
    * Average Estimates in Million</div></div><table><tr><th>Current Year ending 08/31/27</th></tr></table>"""
    url="https://example.test/abc-stock"
    first,second=c.factset(body,"ABC",url)
    assert (first["revenue"],first["operating_income"],first["net_income"])==(2454e6,408e6,-31e6)
    assert first["net_income_common"]==-39e6 and "보통주 귀속" in first["metric_basis"]["net_income_common"]
    assert (first["eps_gaap"],first["eps"],first["bvps"])==(-.82,4.56,10.99)
    assert first["period_end"]=="2027-08-31" and first["metric_sources"]["operating_income"]==url
    assert second["operating_income"]==0 and "revenue" not in second and c.factset(body,"XYZ",url)==[]


def test_issuer_and_statement_currency_must_match(tmp_path):
    lines='new Array("Other Co","Stocks","","","","other|ABC"),new Array("Acme PLC","Stocks","","","","acme|ABC")'
    assert c.suggest(lines,"ABC","Acme PLC")=="acme" and c.suggest(lines,"ABC","Unrelated Inc")==None
    body="""<h1>ABC</h1><p>Market price USD 51</p><table>
    <tr><th>Fiscal Year</th><th>FY 2025</th><th>FY 2026E</th></tr>
    <tr><td>Period Ending</td><td>Dec 31, 2025</td><td>Dec 31, 2026</td></tr>
    <tr><td>Revenue</td><td>3.00B</td><td>4.55B</td></tr>
    <tr><td>Operating Income</td><td>240M</td><td>[PRO]</td></tr></table>"""
    url="https://example.test/forecast"
    assert c.spglobal(body,"ABC",url)==[]
    market_data._write_csv(tmp_path/"universe.csv",["ticker","cik"],[dict(ticker="ABC",cik="123")])
    market_data._write_csv(tmp_path/"123"/"facts.csv",["metric","start","end","value","currency"],
        [dict(metric="revenue",start="2025-01-01",end="2025-12-31",value=3e9,currency="EUR")])
    r,=c.spglobal(body,"ABC",url,tmp_path)
    assert r["currency"]=="EUR" and r["revenue"]==4550e6 and "operating_income" not in r


def test_factset_uses_dated_currency_and_quarterly_numbers():
    body="""<h1>BILI</h1><h2>Bilibili Estimates* in EUR</h2><div><div><table>
    <tr><th></th><th>2027</th><th>2028</th></tr><tr><td>Revenue</td><td>35,460</td><td>38,446</td></tr>
    <tr><td>EPS</td><td>8.05</td><td>9.95</td></tr></table>Average Estimates in Million</div></div>
    <table><tr><th></th><th>Next Quarter ending 03/31/27</th><th>Next Year ending 12/31/27</th></tr>
    <tr><td>Earnings Estimates</td></tr><tr><td>Average Estimate</td><td>1.49 CNY</td><td>8.053 CNY</td></tr>
    <tr><td>Revenue Estimates</td></tr><tr><td>Average Estimate</td><td>8,111 CNY</td><td>35,460 CNY</td></tr></table>"""
    rows=c.factset(body,"BILI","https://example.test/forecasts")
    assert all(r["currency"]=="CNY" for r in rows)
    assert [(r["frequency"],r["revenue"]) for r in rows]==[("quarter",8111e6),("annual",35460e6),("annual",38446e6)]
    assert all(r["frequency"]=="annual" for r in c.factset(body.replace("12/31/27","08/31/27"),"BILI","url"))


def test_matching_ticker_route_skips_redundant_issuer_search(tmp_path,monkeypatch):
    visited=[]
    def fetch(url):
        visited.append(url)
        if url.endswith("/abc-stock"):
            return b"<h1>Acme Corp (ABC)</h1><link rel='canonical' href='https://markets.businessinsider.com/stocks/acme-stock'>"
        return b"<h1>Acme Corp (ABC)</h1>"
    monkeypatch.setattr(c,"fetch",fetch)
    result=c.collect("ABC","Acme Corp",tmp_path)
    assert result["slug"]=="acme" and result["status"]=="no_coverage"
    assert not any("Suggest" in url for url in visited)


def test_mixed_sources_preserve_observation_currency_period_and_analyst_count():
    primary=c.row(2027,"annual","2027-08-31","USD","primary","https://example.test/primary")
    secondary=c.row(2027,"annual",None,"USD","secondary","https://example.test/secondary")
    c.add(primary,"revenue",100,"annual sales")
    c.add(secondary,"revenue",200,"annual sales")
    c.add(secondary,"eps",3,"adjusted EPS")
    secondary["metric_counts"]={"eps":4,"revenue":9}
    merged,=c.merge([[primary],[secondary]])
    assert merged["revenue"]==100 and merged["eps"]==3 and merged["metric_counts"]=={"eps":4}
    assert merged["metric_sources"]["eps"]==secondary["source"] and "eps" not in primary["metric_sources"]
    for changes in (dict(currency="EUR"),dict(period_end="2027-12-31")):
        r,=c.merge([[primary],[{**secondary,**changes}]])
        assert "eps" not in r


def test_yahoo_quarters_do_not_become_annual_or_count_as_net_income():
    url="https://finance.yahoo.com/quote/ABC/analysis/"
    body="""<title>ABC analysis</title><h3>Earnings Estimate</h3><table>
    <tr><th>Currency in USD</th><th>Current Qtr. (Nov 2026)</th><th>Current Year (2027)</th></tr>
    <tr><td>Avg. Estimate</td><td>-.31</td><td>4.11</td></tr>
    <tr><td>No. of Analysts</td><td>2</td><td>5</td></tr></table>"""
    q,annual=c.yahoo(body.replace("-.31","-0.31"),"ABC",url)
    assert (q["period_end"],q["frequency"],q["eps"])==("2026-11-30","quarter",-.31)
    assert annual["frequency"]=="annual" and annual["metric_counts"]["eps"]==5 and "net_income" not in annual


def test_zero_rounded_to_millions_uses_more_precise_sourced_estimate():
    a=c.row(2027,"annual",None,"USD","FactSet · Markets Insider","https://example.test/a")
    b=c.row(2027,"annual",None,"USD","Yahoo Finance","https://example.test/b")
    c.add(a,"revenue",0,"rounded millions")
    c.add(b,"revenue",82000,"issuer estimate")
    blank,=c.merge([[a]])
    assert "revenue" not in blank and "revenue" in blank["metric_status"]
    merged,=c.merge([[a],[b]])
    assert merged["revenue"]==82000 and merged["metric_sources"]["revenue"]==b["source"]
    assert merged["metric_dates"]["revenue"]==b["asof"] and not merged["metric_status"]


def test_published_cap_matches_exact_ticker_regular_close_date_and_currency():
    day=date.today()
    notice=day.strftime("%B ")+str(day.day)
    html=f"""<h1>Example (ABC)</h1><div><span>NasdaqGS - Market</span><span>USD</span></div>
      <div><span title="Market Cap (intraday)">Market Cap (intraday)</span><b>8.929B</b></div>
      <div><div><div><span data-testid="qsp-price">61.60</span></div></div><span>At close: {notice} at 4:00 PM ET</span></div>"""
    assert c.closing_cap(html,"ABC",day.isoformat(),61.60)["value"]==8929e6
    assert c.closing_cap(html,"XYZ",day.isoformat(),61.60) is None
    assert c.closing_cap(html,"ABC",day.isoformat(),60) is None
    assert c.closing_cap(html,"ABC",(day-timedelta(days=1)).isoformat(),61.60) is None


def test_backoff_skips_only_limited_host_and_retries_do_not_queue_duplicates(monkeypatch,tmp_path):
    monkeypatch.setitem(c._hold,"example.com",time.monotonic()+60)
    with pytest.raises(requests.exceptions.RetryError):c.fetch("https://example.com/test")
    queue=c.ConsensusQueue(tmp_path)
    assert queue.request("ABC")["state"]=="pending" and queue.request("ABC")["state"]=="loading"
    market_data._write_json(tmp_path/"consensus"/"DEF.json",
        dict(schema=c.SCHEMA,status="error",ticker="DEF",checked_epoch=time.time()-120))
    assert queue.request("DEF")["state"]=="error" and queue.request("DEF",force=True)["state"]=="pending"
    assert [k for k,_ in queue.urgent]==["ABC","DEF"] and queue.forced=={"DEF"}


def test_cross_currency_uses_same_dated_ecb_rates_and_preserves_source_amounts():
    from forecast import _chart_units
    from exchange_rates import at
    fx=(["2026-07-10","2026-07-13"],{"2026-07-10":{"EUR":1,"JPY":175,"USD":1.05},"2026-07-13":{"EUR":1,"JPY":160,"USD":1.1}})
    row={"currency":"USD","asof":"2026-07-12","revenue":105}
    _chart_units(row,"JPY",fx,None)
    assert row["chart_values"]["revenue"]==pytest.approx(17500) and row["revenue"]==105
    assert row["chart_fx"]["date"]=="2026-07-10" and at(fx,"2026-07-28")== (None,{})


def test_audit_includes_pending_and_uncovered_tickers_and_expires_stale_rows(tmp_path):
    roster=[dict(ticker=s,cik="1",name=s) for s in ["ABC","XYZ","DEF","QRS"]]
    r=c.row(date.today().year+1,"annual",None,"USD","research","https://example.test/forecast")
    for k in ("revenue","operating_income","net_income","eps_gaap"):c.add(r,k,0,k)
    raw=dict(schema=c.SCHEMA,ticker="ABC",status="ready",rows=[r],checked=date.today().isoformat())
    save=lambda t,obj:market_data._write_json(tmp_path/"consensus"/(t+".json"),obj)
    save("ABC",raw)
    save("DEF",{**raw,"ticker":"DEF","rows":[],"status":"error","errors":{"web":"404 missing"}})
    save("QRS",{**raw,"ticker":"QRS","rows":[{**r,"asof":(date.today()-timedelta(days=36)).isoformat()}]})
    a,b,d,e=c.audit(tmp_path,roster)
    assert len({v["ticker"] for v in (a,b,d,e)})==4 and a["full_earnings_years"]==str(r["year"])
    assert a["book_years"]=="" and (b["status"],d["status"],e["status"])==("pending","no_coverage","pending")
    save("ABC",{**raw,"cik":"123","company_name":"Original issuer"})
    assert c.snapshot(tmp_path,"ABC","456","New issuer")=={}
    assert c.snapshot(tmp_path,"ABC","000123","Renamed issuer")["rows"]
