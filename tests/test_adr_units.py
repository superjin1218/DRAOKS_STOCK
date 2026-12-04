import pytest

from forecast import _market, _valuation
from market_data import BASE, _QuarterValuation, _csv


@pytest.mark.parametrize("ticker,start,ratio",[
    ("BILI","2018-03-28",1),("PDD","2018-07-26",4),("JD","2014-05-22",2),("TCOM","2021-03-18",1),
])
def test_filed_ads_terms_and_estimate_denomination(ticker,start,ratio):
    basis=next(r for r in _csv(BASE/"valuation_units.csv") if r["ticker"]==ticker)
    assert (basis["valid_from"],basis["currency"],int(basis["ordinary_shares_per_quote"]))==(start,"CNY",ratio)
    assert basis["source"].startswith("https://www.sec.gov/Archives/edgar/data/")
    market=dict(security_kind="ADR",ordinary_shares_per_quote=ratio,price=24,price_date="2026-12-02",
                market_cap=None,fx={"CNY":{"rate":0.15}})
    estimate=dict(currency="CNY",eps_gaap=5,bvps=20)
    unknown=_valuation(estimate,market,True)
    if ratio==1:
        assert (unknown["forward_per"],unknown["forward_pbr"])==(32,8)
    else:
        assert unknown["forward_per"] is None and unknown["forward_pbr"] is None
    ordinary=_valuation(dict(estimate,per_share_basis="ordinary_share"),market,True)
    assert (ordinary["forward_per"],ordinary["forward_pbr"])==(32/ratio,8/ratio)
    listed=_valuation(dict(estimate,per_share_basis="listed_share"),market,True)
    assert (listed["forward_per"],listed["forward_pbr"])==(32,8)


def test_tcom_ratio_change_cannot_reprice_an_earlier_quote_or_infer_issuer_cap(tmp_path):
    folder=tmp_path/"prices";folder.mkdir()
    (folder/"TCOM.csv").write_text("date,close\n2021-03-17,35\n2021-03-18,35\n")
    before=_market("TCOM","1269238",tmp_path,[],"CNY","2021-03-17")
    after=_market("TCOM","1269238",tmp_path,[],"CNY","2021-03-18")
    assert before["ordinary_shares_per_quote"] is None and before["share_unit_source"] is None
    assert after["ordinary_shares_per_quote"]==1 and after["share_unit_from"]=="2021-03-18"
    assert after["share_unit_source"].endswith("/d27369d20f.htm")
    basis=next(r for r in _csv(BASE/"valuation_units.csv") if r["ticker"]=="TCOM")
    reported=[dict(metric="shares",start="",end="2020-12-31",filed="2021-03-01",
                   currency="shares",value=1_000_000,priority=0,source="filing")]
    engine=_QuarterValuation(reported,{"history":[]},{"valuation_basis":basis},"CNY")
    assert engine._cap("2021-03-18",{"quarter_close":35})[0] is None
