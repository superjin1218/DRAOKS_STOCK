import pytest

from financial_snapshot import valuation_facts
from market_data import BASE, _Facts, _csv, _write_csv
from shareholder_eps import FIELDS, FLAG_FIELDS, extract, allocation_facts,restrict_inferred
from shareholder import filed_rows


SOURCE="https://www.sec.gov/Archives/edgar/data/77/000000007726000001/report.htm"
FILED="2026-10-20"
TABLE=("The following table sets out the computation of basic and diluted earnings per share:"
       "Three Months EndedNine Months EndedSeptember 30,2026September 30,2025September 30,2026September 30,2025"
       "(in millions, except per share data)Numerator:Net income (loss)$120 $(3)$245 $66 "
       "Denominator:Weighted average common shares outstanding100 101 102 103 Basic earnings per share:1.20")


def inputs():
    return [dict(metric="income", start=f"{y}-{start}", end=f"{y}-09-30", currency="USD",
                 filed=FILED, source=SOURCE, value=value, priority=1)
            for start,pair in [("07-01",(120,-3)),("01-01",(245,66))]
            for y,value in zip(("2026","2025"),[n*1_000_000 for n in pair])]


def test_reported_quarter_loss_and_gain_have_independent_boundaries():
    out=extract([TABLE],"10-Q",FILED,SOURCE,inputs())
    assert {(r["start"],r["end"],r["value"]) for r in out}=={
        ("2026-07-01","2026-09-30",120_000_000),("2025-07-01","2025-09-30",-3_000_000),
        ("2026-01-01","2026-09-30",245_000_000),("2025-01-01","2025-09-30",66_000_000)}
    assert all(r["priority"]==0 and r["source"]==SOURCE for r in out)


def test_acquisition_adjusted_or_mismatched_units_cannot_supply_issuer_earnings():
    records=inputs()
    assert not extract(["Unaudited pro forma "+TABLE],"10-Q",FILED,SOURCE,records)
    assert not extract(["Non-GAAP "+TABLE],"10-Q",FILED,SOURCE,records)
    assert not extract([TABLE],"10-Q",FILED,SOURCE,[dict(r,currency="EUR") for r in records])
    assert not extract([TABLE],"6-K",FILED,SOURCE,[dict(r,value=1) for r in records])
    assert not extract([TABLE],"8-K",FILED,SOURCE,[dict(r,source="https://www.sec.gov/elsewhere.htm") for r in records])
    assert len(extract([TABLE],"8-K",FILED,SOURCE,records))==4
    assert not extract([TABLE.replace("$120 $(3)$245 $66","$120 $(3)$245 $66 Less: preferred dividends 3 3 3 3")],
                       "10-Q",FILED,SOURCE,records)


def test_face_income_is_not_an_eps_note_and_repeated_subtables_keep_their_columns():
    dates="September 30, 2026 September 30, 2025"
    label="Net earnings available to common shareholders "
    tail="Weighted average common shares outstanding 100 101 Basic earnings per common share 0.11 0.09 "
    face="Consolidated Statements of Income Three Months Ended "+dates+" (in thousands)"+label+"11,326 9,623 "+tail
    assert not extract([face],"10-Q",FILED,SOURCE,inputs())
    note=("The following table sets out the computation of earnings per common share. Three Months Ended "+
          dates+" (in thousands) "+label+"11,326 9,623 "+tail+
          "Nine Months Ended "+dates+" "+label+"36,292 30,459 "+tail)
    found={(r["start"],r["end"]):r["value"] for r in extract([note],"10-Q",FILED,SOURCE,inputs())}
    assert found[("2026-01-01","2026-09-30")]==36_292_000
    assert found[("2026-07-01","2026-09-30")]==11_326_000
    assert found[("2025-01-01","2025-09-30")]==30_459_000
    after_merger=["The deal was accounted for as a reverse acquisition under ASC 805.",note]
    assert {r["end"] for r in extract(after_merger,"10-Q",FILED,SOURCE,inputs())}=={"2026-09-30"}


def test_live_collection_keeps_the_direct_numerator_over_a_balance_inference(tmp_path):
    folder=tmp_path/"77"
    folder.mkdir()
    r=dict(inputs()[0],metric="cash_income",priority=5,value=83)
    _write_csv(folder/"shareholder_facts.csv",FIELDS,[r])
    _write_csv(folder/"shareholder_eps.csv",FIELDS,[dict(r,priority=0,value=80)])
    _write_csv(folder/"shareholder_supplement.csv",FIELDS,[r])
    assert float(filed_rows("77",tmp_path)[0]["value"])==80


def test_diluted_debt_addback_per_share_and_positive_loss_magnitude_are_separate():
    original="Numerator:Net income (loss)$120 $(3)$245 $66 "
    added="Numerator:Basic: net income $118 $(5)$243 $64 Interest expense related to convertible notes $2 $2 $2 $2 Diluted: net income $120 $(3)$245 $66 "
    assert not extract([TABLE.replace(original,added)],"10-Q",FILED,SOURCE,inputs())
    per_share=("Net income allocable to common shareholders $120 $(3)$245 $66 "
               "Earnings (loss) per common share, basic and diluted Net income from continuing operations 1 2 3 4 "
               "Net income allocable to common shareholders $1.2 $(0.03)$2.45 $0.66 ")
    assert not extract([TABLE.replace(original,per_share)],"10-Q",FILED,SOURCE,inputs())
    kn=("Basic earnings (loss) per common share: Earnings from continuing operations $1 $1 $2 $1 "
        "(Loss) earnings from discontinued operations $0 $0 $0 $0 Net earnings (loss) $1 $(1) $2 $1 ")
    assert not extract([TABLE.replace(original,kn)],"10-Q",FILED,SOURCE,inputs())
    bfam=("Allocation of net income to common stockholders: Common stock$117 $3 $240 $55 "
          "Unvested participating shares$3 $0 $5 $11 Net income $120 $3 $245 $66 ")
    assert not extract([TABLE.replace(original,bfam)],"10-Q",FILED,SOURCE,inputs())
    loss=TABLE.replace(original,"Numerator:Net loss $120 $3 $245 $66 ")
    negative=extract([loss],"10-Q",FILED,SOURCE,[dict(r,value=-abs(r["value"])) for r in inputs()])
    assert len(negative)==4 and all(r["value"]<0 for r in negative)
    mixed=TABLE.replace(original,"Numerator:Net loss $(120) $3 $(245) $66 ")
    assert {(r["end"][:4],r["value"]>0) for r in extract([mixed],"10-Q",FILED,SOURCE,inputs())}=={("2026",False),("2025",True)}


def test_allocated_common_caption_and_expiry_of_two_class_inference(tmp_path):
    block=TABLE.replace("Numerator:Net income (loss)", "Less: Earnings allocated to participating securities 10 1 11 5 Net earnings allocated to common shareholders")
    assert len(extract([block],"10-Q",FILED,SOURCE,inputs()))==4
    folder=tmp_path/"77";folder.mkdir()
    early=dict(inputs()[0],metric="cash_income",priority=5,value=125_000_000,filed="2026-10-05")
    _write_csv(folder/"shareholder_facts.csv",FIELDS,[early])
    companyfacts={"facts":{"us-gaap":{"ParticipatingSecuritiesDistributedAndUndistributedEarningsLossBasic":{
        "units":{"USD":[dict(start=early["start"],end=early["end"],filed=FILED,val=5_000_000,
                             accn="0000000077-26-000001",form="10-Q")]}}}}}
    flags=allocation_facts(companyfacts,"77")
    _write_csv(folder/"shareholder_allocations.csv",FLAG_FIELDS,flags)
    rows,_=valuation_facts("77",tmp_path)
    assert rows[0]["valid_before"]==FILED and rows[0]["source"]==SOURCE
    assert _Facts(rows,"2026-10-19","USD").flow["cash_income"]["2026-09-30"][0]==125_000_000
    assert "2026-09-30" not in _Facts(rows,FILED,"USD").flow["cash_income"]
    _write_csv(folder/"shareholder_eps.csv",FIELDS,[dict(early,filed=FILED,value=120_000_000,priority=0)])
    rows,_=valuation_facts("77",tmp_path)
    assert _Facts(rows,FILED,"USD").flow["cash_income"]["2026-09-30"][0]==120_000_000


def test_direct_basic_eps_amount_wins_same_filing_regardless_of_fact_iteration_order():
    row=dict(inputs()[0],priority=0,value=210_508_000)
    basic=dict(row,metric="cash_income",value=154_185_000)
    for records in ([row,basic],[basic,row]):
        assert _Facts(records,FILED,"USD").flow["cash_income"]["2026-09-30"][0]==154_185_000


def test_annual_allocation_expires_contained_parent_only_quarter_from_filing_date():
    direct=dict(inputs()[0],metric="cash_income",value=1_806_000_000,priority=0)
    parent=dict(direct,priority=5,value=1_816_000_000)
    linked=dict(start="2026-01-01",end="2026-12-31",filed="2027-02-11",currency="USD")
    unrelated=dict(linked,start="2026-09-01",end="2027-02-28",filed="2027-01-30")
    rows=restrict_inferred([parent,direct],[linked,unrelated])
    assert rows[0]["valid_before"]=="2027-02-11" and "valid_before" not in rows[1]
    assert _Facts(rows[:1],"2027-02-10","USD").flow["cash_income"]["2026-09-30"][0]==1_816_000_000
    assert "2026-09-30" not in _Facts(rows[:1],"2027-02-11","USD").flow["cash_income"]
    assert _Facts(rows,"2027-02-11","USD").flow["cash_income"]["2026-09-30"][0]==1_806_000_000


def test_early_sec_document_replays_from_the_issuer_cache_when_contexts_arrive(tmp_path):
    import gzip
    import json
    from shareholder_eps import reviewed,retry_after_facts
    base=tmp_path/"data";folder=base/"77"
    reviewed("77",base,[TABLE],FILED,SOURCE,"10-Q")
    assert _csv(folder/"shareholder_eps_pending.csv")[0]["source"]==SOURCE
    assert not (folder/"shareholder_eps.csv").is_file()
    cache=tmp_path/".cache"/"filing-research"/"texts"
    cache.mkdir(parents=True)
    (cache/"0000000077-26-000001.json.gz").write_bytes(gzip.compress(json.dumps({"url":SOURCE,"blocks":[TABLE]}).encode()))
    retry_after_facts("77",folder,inputs())
    assert not _csv(folder/"shareholder_eps_pending.csv")
    assert len(_csv(folder/"shareholder_eps.csv"))==4


@pytest.mark.parametrize("cik,end,value",[
    ("1730168","2026-08-02",38_265_000_000),("6951","2026-10-25",10_088_000_000),
    ("2023554","2026-10-02",19_422_000_000),("1973239","2026-09-30",936_000_000)])
def test_published_large_issuer_numerators(cik,end,value):
    rows,_=valuation_facts(cik,BASE)
    assert _Facts(rows,"2026-12-02","USD").trailing_common_income(end)==value


def test_rjet_company_identity_through_valuation_facts_and_forecast():
    from forecast import _records
    facts,_=valuation_facts("810332",BASE)
    before=_Facts(facts,"2025-11-24","USD")
    mesa=before._bridge_periods["cash_income"]["2025-01-01","2025-09-30"]
    assert float(mesa["value"])==-51_898_000 and mesa["valid_before"]=="2025-11-25"
    assert "000119312525290256" in mesa["source"]
    after=_Facts(facts,"2025-11-26","USD")
    assert ("2025-01-01","2025-09-30") not in after._bridge_periods["cash_income"]
    now=_Facts(facts,"2026-12-01","USD")
    assert now.trailing_common_income("2026-09-30")==97_700_000
    expected={"2025-12-31":5_000_000,"2026-03-31":26_900_000,"2026-06-30":31_200_000,"2026-09-30":34_600_000}
    for end,amount in expected.items():
        assert now.flow["cash_income"][end][0]==amount and len(now._quarter_evidence["cash_income"][end][1])==1
    _,old,_=_records("810332",BASE,"USD","2025-11-24")
    _,current,_=_records("810332",BASE,"USD","2026-12-01")
    key=("net_income","2025-01-01","2025-09-30")
    assert float(old[key]["value"])==-51_898_000 and float(current[key]["value"])==71_200_000
