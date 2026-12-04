import csv
from pathlib import Path

import pytest

import report_methods as report


ROOT = Path(__file__).resolve().parents[1] / "data"
EXAMPLES = {
    "AVAV": ("orders",[120,100],1.2), "LRCX": ("hardware",[50,2],100),
    "FSLR": ("solar",[13.5e9,44],13.5/44), "DDOG": ("saas",[100,105,5],110),
    "COST": ("consumer",[100,20],2000), "FANG": ("commodities",[100,70],7000),
    "MRNA": ("biotech",[80,20],4), "HBAN": ("banks",[1000,3],30),
    "ACGL": ("insurance",[100,95],5), "EQIX": ("reit",[5,5],100),
    "XEL": ("utility",[1000,50,10],50), "GOOGL": ("platform",[100,15],15),
}


def setup_input():
    return dict(as_of="2026-11-19",sources=[dict(id="src",published="2026-10-29",text="")])


def observed(value,unit):
    return dict(value=value,unit=unit,period="2026-09-30",source="src")


def test_runtime_catalog():
    assert len(report.ROLES)==26 and len(report.SKILLS)==46 and len(report.PROFILES)==12
    assert report.ROLES["A24"]["skills"]==["S41"]
    assert report.ROLES["A25"]["skills"]==["S46"]
    assert sorted(k for role in report.ROLES.values() for k in role["skills"])==sorted(report.SKILLS)
    assert all(all(skill.values()) for skill in report.SKILLS.values())


def test_income_scope_survives_frozen_legacy_reports_and_quarter_bridges():
    def fact(metric,start,end,value,priority):
        return dict(metric=metric,start=start,end=end,value=value,priority=priority,currency="USD",
                    source="https://example.com/filing",filed="2026-10-27")

    periods=[("2025-07-01","2025-09-30"),("2025-10-01","2025-12-31"),
             ("2026-04-01","2026-06-30"),("2026-07-01","2026-09-30")]
    facts=[fact("revenue",start,end,1000,0) for start,end in periods]
    facts.extend([fact("income","2025-01-01","2025-09-30",350,1),
                  fact("income","2025-01-01","2025-12-31",450,0),
                  fact("income","2025-07-01","2025-09-30",25,1),
                  fact("income","2026-04-01","2026-06-30",686,0),
                  fact("income","2026-07-01","2026-09-30",680,0)])
    e=dict(setup_input(),facts=facts)
    result=report.build_model({"ticker":"HBAN"},e)["history"]
    assert result["income_label"]=="보통주 귀속 순이익"
    assert [r["income"] for r in result["quarters"]]==[None,None,686,680]
    legacy={"quarters":[{"date":end,"income":999,"revenue":1000} for _,end in periods]}
    recovered=report.publication_history(e,legacy)
    assert [r["income"] for r in recovered["quarters"]]==[None,None,686,680]
    assert all(r["income"]==999 for r in legacy["quarters"])


def test_bank_contract_fee_revenue_cannot_fill_missing_total_revenue():
    period=[("2026-01-01","2026-03-31"),("2026-04-01","2026-06-30"),("2026-07-01","2026-09-30")]
    records=[dict(metric="revenue",start=a,end=b,filed="2026-10-27",currency="USD",source="https://example.org/q",priority=0,value=v)
             for (a,b),v in zip(period,[472,502,484])]
    records += [dict(records[0],priority=-20,value=2573),dict(records[2],priority=-19,value=2791)]
    e=dict(setup_input(),facts=records)
    _,_,hist,_=report._reports_history(e,"banks")
    assert [q["revenue"] for q in hist["quarters"]]==[2573,None,2791]
    old={"income_label":"보통주 귀속 순이익","quarters":[dict(date=b,revenue=502) for a,b in period]}
    assert [q["revenue"] for q in report.publication_history(e,old,"banks")["quarters"]]==[2573,None,2791]
    assert old["quarters"][1]["revenue"]==502


@pytest.mark.parametrize("ticker",EXAMPLES)
def test_sector_equations_and_valuation(ticker):
    with (ROOT/"universe.csv").open(encoding="utf-8-sig",newline="") as f:
        item = next(r for r in csv.DictReader(f) if r["ticker"]==ticker)
    with (ROOT/"nasdaq_industries.csv").open(encoding="utf-8-sig",newline="") as f:
        item.update(next(r for r in csv.DictReader(f) if r["ticker"]==ticker))
    key, values, expected = EXAMPLES[ticker]
    evidence = setup_input()
    profile = report.PROFILES[key]
    assert report.select_profile(item,evidence)==key
    empty = report.build_model(item,evidence)
    assert empty["gaps"] and empty["valuation"]["status"]=="withheld"
    data = {k:observed(v,unit.replace("ccy","USD")) for (k,unit),v in zip(profile["drivers"].items(),values)}
    basis = profile["valuation_input"]
    if basis != profile["metric"]:
        data[basis]=observed(10,profile["valuation_unit"].replace("ccy","USD"))
    data.update(valuation_multiple=observed(8,"x"),available_cash=observed(80,"USD"),
                interest_bearing_debt=observed(15,"USD"),other_senior_claims=observed(5,"USD"),
                participating_common_shares=observed(10,"shares"))
    evidence["observations"]=data
    model = report.build_model(item,evidence)
    assert model["sector_kpis"][0]["value"]==pytest.approx(expected)
    assert model["valuation"]["status"]=="conditional"
    assert any(row["name"]=="보통주 1주 가치 역산" and row["status"]=="pass" for row in model["checks"])
    data[next(iter(profile["drivers"]))]["period"]="2025-09-30"
    assert report.build_model(item,evidence)["sector_kpis"]==[]


def test_audited_example_cash_and_dilution():
    row = dict(cfo=-10e6,capex=5e6,principal=0,committed=0)
    answer=report.financing_schedule(100e6,20e6,[row,row,row,dict(row,principal=80e6,committed=20e6)],
                                    100e6,4,.05)
    assert answer["balances"]==[85e6,70e6,55e6,-20e6]
    assert answer["shortfall"]==40e6
    assert answer["new_shares"]==pytest.approx(10526315.789)
    assert answer["ownership_dilution"]==pytest.approx(.0952381)
    assert report.settle_security("cb_shares",100,4)==dict(debt=-100,shares=25,cash=0)
    assert report.settle_security("cb_cash",100,4)==dict(debt=-100,shares=0,cash=-100)
    assert report.settle_security("cb_net_shares",100,4,5)==dict(debt=-100,shares=5,cash=-100)
    assert report.settle_security("warrant_exercise",10,4)==dict(debt=0,shares=10,cash=40)
    assert report.settle_security("warrant_cashless",10,4,5)["shares"]==pytest.approx(2)
    assert report.settle_security("resale",20,4)==dict(debt=0,shares=0,cash=0)
    with pytest.raises(ValueError):
        report.settle_security("warrant_cashless",10,4,0)


def test_frozen_real_filing_forecast_and_later_restatement():
    with (ROOT/"1274494"/"facts.csv").open(encoding="utf-8-sig",newline="") as f:
        facts=list(csv.DictReader(f))
    item=dict(ticker="FSLR",name="First Solar")
    evidence=dict(setup_input(),facts=facts)
    model=report.build_model(item,evidence)
    for scenario in model["scenarios"].values():
        assert (len(scenario["quarters"]),len(scenario["years"]))==(8,3)
        assert scenario["quarters"][0]["period"]=="FY2026 Q4"
        assert scenario["years"][0]["actual_quarters"]==3
    target=next(r for r in facts if r["end"]=="2026-09-30" and r["metric"]=="revenue")
    facts.append(dict(target,value=999999999999,filed="2026-11-20"))
    assert report.build_model(item,evidence)==model
    assert not any(c["status"]=="fail" for c in model["checks"])


def test_no_unconfirmed_analyst_input_and_invalid_balance():
    evidence=setup_input()
    evidence["sources"][0]["text"]="44 GW of contracted solar modules. The transaction price was pending."
    key="backlog_gw"
    common=dict(metric=key,value=44,period="2026-09-30",unit="GW",source_id="src")
    investigations={"A10":{"observations":[dict(common,quote="A total of 44 GW available today.")]}}
    assert not report._observations(evidence,investigations)
    investigations["A10"]["observations"]=[dict(common,quote="44 GW of contracted solar modules.")]
    assert report._observations(evidence,investigations)["company"][key]["value"]==44
    evidence["sources"][0]["published"]="2026-11-20"
    assert not report._observations(evidence,investigations)
    checks=report.audit_model({"identities":dict(assets=100,liabilities=40,total_equity=50)})
    assert checks[0]["status"]=="fail"


def test_cash_and_contracts_are_connected_only_with_full_evidence():
    evidence=setup_input()
    q=report._capital_contracts({"cb_shares:2028":{"remaining_principal":observed(100,"USD"),
                                    "strike":observed(4,"USD/share")}},"USD")[0]
    assert q["changes"]==dict(cash=0,debt=-100,shares=25)
    periods=["FY2026 Q4","FY2027 Q1","FY2027 Q2","FY2027 Q3","FY2027 Q4","FY2028 Q1","FY2028 Q2","FY2028 Q3"]
    base=dict(quarters=[dict(period=p) for p in periods])
    values={"forecast_cfo_after_interest":-10,"planned_capex":5,"principal_due":0,"available_committed_financing":0}
    prop=[]
    quotes=[]
    for i,p in enumerate(periods):
        for k,v in values.items():
            if k=="principal_due" and i==3:
                v=80
            quote=f"{p} {k} is USD {v}."
            prop.append(dict(metric=k,unit="USD",source_id="src",period=p,quote=quote,value=v))
            quotes.append(quote)
    evidence["sources"][0]["text"]=" ".join(quotes)
    investigate={"A15":{"observations":prop}}
    anchor={"opening_available_cash":observed(100,"USD"),"minimum_cash":observed(20,"USD"),
            "existing_common_shares":observed(100,"shares"),"issue_price":observed(4,"USD/share"),
            "issue_fee":observed(5,"%")}
    answer=report._funding_model(evidence,investigate,anchor,base,"USD")
    assert answer["status"]=="conditional" and answer["shortfall"]==120
    assert answer["all_equity"]["shortfall"]==120
    del prop[0]
    assert report._funding_model(evidence,investigate,anchor,base,"USD")["status"]=="withheld"
    assert report._quoted_value("Reported $13.5 billion in obligations.",13.5e9,"USD")
    assert not report._quoted_value("Reported $13.5 billion in obligations.",13.5,"USD")


@pytest.mark.parametrize("key",report.PROFILES)
def test_each_sector_drives_future_income_or_nav_and_valuation(key):
    profile=report.PROFILES[key]
    inputs={k:observed(10,unit.replace("ccy","USD")) for k,unit in
            {**profile["forecast_inputs"],**profile["earnings_bridge_inputs"]}.items()}
    for row in inputs.values():
        row["period"]="2026Q3"
    inputs["participating_common_shares"]["value"]=100
    scenarios={k:dict(quarters=[dict(year=2026,period="FY2026 Q4",revenue=100,operating_income=10)],
                      years=[dict(year=2026,revenue=100,operating_income=10)]) for k in ("base","bull","bear")}
    result=report._sector_projection(key,scenarios,setup_input(),{},inputs,"USD")
    assert result["status"]=="conditional"
    strong=scenarios["bull"]["quarters"][0]
    weak=scenarios["bear"]["quarters"][0]
    impact=strong["sector_sensitivity"]
    assert impact["value_per_share_change"]>0
    assert weak["sector_sensitivity"]["value_per_share_change"]<0
    if impact["revenue_change"] is not None:
        assert strong["revenue"]>100 and strong["operating_income"]>10
        assert scenarios["bull"]["years"][0]["revenue"]==strong["revenue"]
    elif key not in ("biotech","reit"):
        assert impact["net_income_change"]>0
    incomplete=report._sector_projection(key,scenarios,setup_input(),{},{},"USD")
    assert incomplete["status"]=="withheld" and incomplete["missing"]
