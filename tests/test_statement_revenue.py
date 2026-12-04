from datetime import date

from market_data import _Facts
from statement_revenue import BANK, PRIORITY, SALES, face_rule, live_observations


def test_income_statement_prefers_consolidated_revenue_and_bank_operating_income():
    assert face_rule([(SALES[0],"Revenue"),("Revenues","Total revenue, net")],False)==("Revenues",)
    assert face_rule([("Revenues","Sales and merchandising revenues")],False)==("Revenues",)
    assert face_rule([(SALES[0],"Network revenue")],False)==()
    bank=[(BANK[0],"Net interest income"),(BANK[1],"Total noninterest income"),("Revenues","Other income")]
    assert face_rule(bank,True)==BANK and face_rule(bank,False)==()
    assert face_rule([(BANK[1],"Total noninterest income")],True)==()


def test_both_bank_components_must_belong_to_one_filing_period_and_currency(tmp_path,monkeypatch):
    monkeypatch.setattr("statement_revenue.manifest",lambda _:{"rules":{"99":{"tags":BANK,"filed":"2024-01-01"}}})
    def obs(v,**kwargs):
        return dict(accn="123",form="10-Q",start="2025-01-01",end="2025-03-31",filed="2025-05-01",val=v,**kwargs)
    first=obs(60);second=obs(12)
    def payload(currency):
        return {"facts":{"us-gaap":{BANK[0]:{"units":{"USD":[first]}},BANK[1]:{"units":{currency:[second,{**second,"accn":"different"}]}}}}}
    assert not live_observations(payload("EUR"),"99",tmp_path)
    r,=live_observations(payload("USD"),"99",tmp_path)
    assert r["value"]==72 and r["priority"]==PRIORITY+1
    old={**r,"priority":0,"value":10}
    values=_Facts([old,r],date.today().isoformat(),"USD").flow["revenue"]
    assert values["2025-03-31"][0]==72


def test_bundled_corrections_reconcile_to_the_three_annual_filings():
    from pathlib import Path
    from statement_revenue import observations
    data=Path(__file__).resolve().parents[1]/"data"
    for cik,start,end,filed,expected in (
        ("821026","2025-01-01","2025-12-31","2026-02-18",11008928000),
        ("1820953","2025-07-01","2026-06-30","2026-08-27",4261082000),
        ("109380","2025-01-01","2025-12-31","2026-02-24",3385000000)):
        values={float(r["value"]) for r in observations(data,cik)
                if (r["start"],r["end"],r["filed"],r["currency"])==(start,end,filed,"USD")}
        assert values=={expected}


def test_company_specific_bank_total_and_its_effective_filing(tmp_path,monkeypatch):
    custom="NoninterestIncomeExpenseNet"
    tags=(BANK[0],custom)
    assert face_rule([(tags[0],"Net interest income"),(custom,"Total noninterest income")],True)==tags
    assert face_rule([(tags[0],"Net interest income"),(custom,"Service fee income")],True)==()
    cfg={"tags":tags,"filed":"2026-11-04","accession":"confirmed"}
    monkeypatch.setattr("statement_revenue.manifest",lambda _:{"rules":{"7":cfg}})
    def concept(v):
        return {"units":{"USD":[dict(accn=a,start="2026-07-01",end="2026-09-30",form="10-Q",
                                      filed=cfg["filed"],val=v) for a in ("confirmed","different")]}}
    r,=live_observations({"facts":{"us-gaap":{BANK[0]:concept(18434000)},"fvcb":{custom:concept(303000)}}},"7",tmp_path)
    assert r["value"]==18737000 and "confirmed" in r["source"]


def test_fvcb_annual_and_quarterly_face_totals():
    from pathlib import Path
    from statement_revenue import observations
    records=observations(Path(__file__).resolve().parents[1]/"data","1675644")
    for start,end,value in [("2025-01-01","2025-12-31",67406000),("2026-07-01","2026-09-30",18737000)]:
        vals=[float(r["value"]) for r in records if r["start"]==start and r["end"]==end]
        assert value in vals
