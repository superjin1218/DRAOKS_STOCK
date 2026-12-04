from datetime import date

import pytest

from exchange_rates import BCRA, SOURCE, ars_table, bcra_source, bcra_values, rate_on
from forecast import _chart_units
from market_data import _QuarterValuation


def test_bcra_quotes_are_ars_per_usd_and_conflicting_dates_are_omitted():
    def group(day,*values):
        return dict(fecha=day,detalle=[dict(codigoMoneda="USD",tipoPase=0,tipoCotizacion=v) for v in values])
    first=date(2026,11,30)
    last=date(2026,12,2)
    page=dict(status=200,results=[group("2026-11-30",1590,1590),group("2026-12-01",1600,1610),
                                  group("2026-12-02",1615)])
    assert bcra_values([page],first,last)=={"2026-11-30":1590,"2026-12-02":1615}
    page["results"][0]["detalle"][0]["codigoMoneda"]="EUR"
    with pytest.raises(ValueError):bcra_values([page],first,last)


def test_cross_rates_require_both_banks_on_one_recent_date():
    ecb=(["2026-11-30","2026-12-01"],{"2026-11-30":{"EUR":1,"USD":1.2},"2026-12-01":{"EUR":1,"USD":1.5}})
    ars=(["2026-11-30","2026-12-02"],{"2026-11-30":1600,"2026-12-02":1615})
    direct=rate_on(ecb,ars,"2026-12-03","ARS","USD")
    assert direct["date"]=="2026-12-02" and direct["rate"]==pytest.approx(1/1615)
    assert direct["sources"]==[bcra_source("2026-12-02")]
    cross=rate_on(ecb,ars,"2026-12-03","EUR","ARS")
    assert cross["date"]=="2026-11-30" and cross["rate"]==1920 and cross["sources"]==[bcra_source("2026-11-30"),SOURCE]
    assert rate_on(ecb,ars,"2026-12-07","ARS","EUR")["rate"]==pytest.approx(1/1920)
    assert rate_on(ecb,ars,"2026-12-08","ARS","EUR") is None
    assert rate_on(ecb,ars,"2026-11-29","ARS","USD") is None
    assert rate_on(ecb,ars,"2026-12-10","ARS","USD") is None


def test_chart_only_translates_the_selected_estimate():
    ars=(["2026-12-02"],{"2026-12-02":1615})
    row=dict(currency="USD",asof="2026-12-03",revenue=1_010_000_000,
             metric_comparisons={"revenue":{"selection":"primary","observations":[
                 dict(selected=True,currency="USD",value=1_010_000_000),
                 dict(selected=False,currency="USD",value=1_570_000_000_000)]}})
    _chart_units(row,"ARS",([],{}),None,ars)
    assert row["chart_values"]["revenue"]==1_631_150_000_000 and row["revenue"]==1_010_000_000
    assert row["chart_fx"]["source"]==bcra_source("2026-12-02")
    row["revenue"]=1_570_000_000_000
    _chart_units(row,"ARS",([],{}),None,ars)
    assert row["chart_values"]["revenue"] is None


def test_quarterly_psr_translates_reported_revenue_to_quote_currency(tmp_path):
    (tmp_path/"ars_usd.csv").write_text("date,ars_per_usd,source\n2024-03-28,100,"+BCRA+"\n",encoding="utf8")
    base=dict(start="2023-01-01",end="2023-12-31",filed="2024-02-01",source="filing",priority=0,currency="ARS")
    facts=[dict(base,metric="revenue",value=4000),dict(base,metric="shares",value=5,start="",currency="shares")]
    prices=dict(_fx_directory=tmp_path,history=[dict(date="2024-03-28",close=16)])
    q=_QuarterValuation(facts,prices,dict(ordinary_single_class=True),"ARS").calculate("2024-03-31")
    assert q["psr"]==pytest.approx(2) and q["fx_rate"]==pytest.approx(.01)
    assert q["fx_date"]=="2024-03-28" and q["fx_source"]==bcra_source("2024-03-28")
