from datetime import date
import json
import sqlite3

import sector_watch as watch


def test_competition_disclosure_preserves_named_drug_developers(tmp_path):
    quote="Our key competitors, focused on this indication, include Example Therapeutics and Sample Pharma."
    entries=[(quote," Example Therapeutics and Sample Pharma."),(quote.replace(",","")," Example Therapeutics and Sample Pharma.")]
    with sqlite3.connect(tmp_path/"filing_research.sqlite3") as db:
        db.execute("CREATE TABLE filings(accession TEXT,cik TEXT,filed TEXT,url TEXT)")
        db.execute("CREATE TABLE peer_passages(accession TEXT,named TEXT)")
        db.execute("INSERT INTO filings VALUES ('x','1','2026-03-02','https://www.sec.gov/filing')")
        db.execute("INSERT INTO peer_passages VALUES ('x',?)",(json.dumps(entries),))
    assert [r["quote"] for r in watch.named_competitors(tmp_path,"1",date(2026,12,3))]==[quote]


def test_sector_observations_use_filing_cutoff_and_exact_measure(tmp_path):
    now=date.today()
    filed=now.replace(year=now.year-1).isoformat()
    record=dict(cik="123",form="10-K",filed=filed,period=filed)
    url="https://www.sec.gov/Archives/edgar/data/123/000000012325000001/annual.htm"
    words=["We operate a fleet of cruise ships for use in ocean tourism.",
           "Our cruise occupancy was 109.2% in 2025.","We expect our cruise occupancy to reach 115.2% in 2027.",
           "We held approximately 22% of the global cruise market sales volume in 2025.",
           "We accounted for 4% of the market capitalization of all listed companies."]
    watch.extract_document(tmp_path,record,words,url)
    watch.extract_document(tmp_path,record,words,url)
    market=dict(code="CONS.HOSP.CRUISE",label="크루즈",date=filed,source=url,quote=words[0])
    data=watch.for_company(tmp_path,"CC","123",[market])
    occ=next(r for r in data["sector_watch"] if r["key"]=="occupancy")
    assert [r["value"] for r in occ["observations"]]==["109.2%"]
    assert [r["value"] for r in data["market_share_evidence"]]==["약 22%"]
    assert data["market_share_evidence"][0]["geography"]=="global"
    old=watch.for_company(tmp_path,"CC","123",[market],date.fromisoformat(filed).replace(year=now.year-2))
    assert not old["market_share_evidence"] and not any(r["observations"] for r in old["sector_watch"])
    industry=watch.for_industry(tmp_path,"CONS.HOSP.CRUISE",dict(name_ko="크루즈"),[dict(cik="123",ticker="CC",source=url)])
    occ=next(r for r in industry["sector_watch"] if r["key"]=="occupancy")
    assert occ["observations"][0]["ticker"]=="CC"
    assert industry["market_share_evidence"]==[dict(data["market_share_evidence"][0],ticker="CC")]


def test_issuer_dialysis_activity_preserves_units_period_and_owner():
    line="As of September 30, 2026, Fresenius Medical Care treated 289,014 patients in 3,512 dialysis clinics worldwide."
    points=watch.extract(dict(form="6-K",cik="1333141"),[line])
    assert [(r["key"],r["value"],r["period"]) for r in points]==[
        ("dialysis_patients","289,014명","2026-09-30"),("dialysis_clinics","3,512곳","2026-09-30")]
    assert not watch.extract(dict(form="6-K",cik="123"),[line])
    line="Total U.S. dialysis treatments for the third quarter of 2026 were 7,329,644, or an average of 92,780 treatments per day."
    row,=watch.extract(dict(form="8-K",cik="927066"),[line])
    assert watch._observation(dict(row,filed="2026-10-29",source="sec"))["value"]=="7,329,644회"
    assert row["period"]=="2026 Q3" and not watch._observation(dict(row,value="100회"))


def test_distinct_products_and_counties_keep_their_own_share():
    quote=("For fiscal 2025, we had an approximately 41% share of the online sports betting market in the states where FanDuel sportsbook was live "
           "and an approximately 27% share of the iGaming market in states where FanDuel casino was live based on the gross gaming revenue.")
    row=dict(kind="share",key="the online sports betting market",value="41%",scope="",basis="",quote=quote,source="sec",filed="2026-03-01")
    assert [(r["market"],r["value"]) for r in watch.market_shares(row)]==[("online sports betting","약 41%"),("iGaming","약 27%")]
    quote=("As of June 30, 2025, we had 4.72% of the FDIC insured deposit market share in Albany County, "
           "19.38% of the FDIC insured deposit market share in Rensselaer County.")
    row.update(key="FDIC insured deposit market share in Albany County",value="4.72%",quote=quote)
    assert [(r["geography"],r["value"]) for r in watch.market_shares(row)]==[("Albany County","4.72%"),("Rensselaer County","19.38%")]


def test_ownership_reference_ends_and_ancillary_uses():
    row=watch.extract({"form":"10-K"},["We provide capital dredging services for customers in port authorities."])[0]
    assert row["key"]=="IND.BUILD.DREDGE" and row["scope"]=="port authorities"
    for example in ("We may provide capital dredging services for customers in port authorities.",
                    "We provide equipment to companies that perform capital dredging services."):
        assert not watch.extract({"form":"10-K"},[example])
    assert not watch.current_role(dict(key="IND.LOG.RAIL.LEASE",quote="We lease railcars to transport coal to our facilities."))
    assert watch.current_role(dict(key="IND.LOG.RAIL.LEASE",quote="We lease railcars to shippers on long-term contracts."))
    assert not watch.current_role(dict(key="FIN.INS.PC.WORKERS",quote="We offer workers’ compensation insurance on behalf of insurance carriers."))
    assert not watch.current_role(dict(key="FIN.INS.PC.SURETY",quote="We also issue surety bonds as an alternative to letters of credit."))
    lease=watch.extract(dict(form="10-K"),["We own a lease fleet of railcars that originate primarily from our manufacturing operations."])
    assert len(lease)==1 and watch.current_role(lease[0])


def test_specialist_basis_has_source_and_fine_product_scope(tmp_path):
    folder=tmp_path/"815097";folder.mkdir()
    url="https://www.sec.gov/Archives/edgar/data/815097/000081509726000007/ccl-20251130.htm"
    release=dict(id="CCL-k",published="2026-01-27",url=url,locator="Item 1",
                 text="2025년 272,460 / 764,310. 2024년 269,970 / 733,010.")
    (folder/"research-supplement.json").write_text(json.dumps([release]),encoding="utf-8")
    s,_=watch._references(tmp_path,"815097",date(2026,1,27))
    assert s[0]["value"]=="35.6%" and s[0]["source"]==url and s[0]["period"]=="2025년 말"
    assert not watch._references(tmp_path,"815097",date(2026,1,26))[0]
    assert "permit" in {r["key"] for r in watch.measures("SEMI.MAT.WAFER.INP")}
    assert "ships" not in {r["key"] for r in watch.measures("CONS.HOSP.CRUISEPORT")}
    assert watch.measures("NQ.EXCHANGE")[0]["key"]=="core"


def test_kpi_comparison_table_and_hypothetical_are_not_sector_observations():
    for quote in ("Combined ratio 92.2% 125.0% 74.3%.","We expect the facility to reach occupancy of 95% or greater."):
        for r in watch.extract(dict(form="10-Q"),[quote]):
            assert watch._observation(dict(r,source="https://issuer.example",filed="2025-07-01")) is None
    assert not watch.relevant_measure("CONS.HOSP.CRUISE","occupancy",{"quote":"Our property occupancy was 92%."})


def test_carnival_operator_segments_exclude_cruise_support():
    from segment_markets import mapped
    url="https://www.sec.gov/Archives/edgar/data/815097/000081509726000107/ccl-20260831.htm"
    rows=[dict(source=url,period="2026-06-01 ~ 2026-08-31",name=name,pct=weight) for name,weight in
          (("North America Segment",65.71),("Europe Segment",30.90),("Cruise",1.14),("Tour And Other",2.25))]
    finding=next(r for r in mapped("815097",rows) if r["code"]=="CONS.HOSP.CRUISE")
    assert round(finding["weight"],2)==96.61 and "North America" in finding["quote"]


def test_fdic_profiles_match_distinct_bank_when_no_cik(tmp_path):
    import csv
    filename=tmp_path/"fdic_sector_history.csv"
    end=date.fromisoformat(watch.bounds()[1])
    dates=(end.replace(year=end.year-1,month=9,day=30).isoformat(),end.isoformat())
    with filename.open("w",encoding="utf-8",newline="") as out:
        writer=csv.DictWriter(out,"cert ticker cik bank scope period net_interest_margin_fdic LNCI source".split());writer.writeheader()
        for cert,symbol,ratio in (("25","A","0.30"),("99","B","0.40")):
            for day in dates:
                writer.writerow(dict(cert=cert,ticker=symbol,cik="",bank=symbol,scope="listed_bank",period=day,
                    net_interest_margin_fdic="0",LNCI=ratio,source="https://api.fdic.gov/"+cert))
    market=dict(code="FIN.BANK.LEND.CI",label="기업대출",date=dates[-1],source="https://api.fdic.gov/25")
    issuer=watch.for_company(tmp_path,"A","",[market])
    points=next(r["observations"] for r in issuer["sector_watch"] if r["key"]=="loan_LNCI")
    assert len(points)==2 and all(r["value"]=="30.00%" and r["source"].endswith("/25") for r in points)


def test_reported_share_preserves_basis_estimates_and_comparative_period():
    text="Our total market share of deposits in West County was approximately 4.41% in 2025 compared to 4.10% in 2024."
    point=watch.share_statements([text])[0]
    assert point["value"]=="약 4.41%" and point["period"]=="2025" and point["scope"]=="West County" and point["basis"]=="deposits"
    assert not watch.share_statements(["Our competitor had 42% market share in the US pizza industry in 2025."])
    assert not watch.share_statements(["Our investors collectively represented 22% market share of US deposits."])
    assert not watch.share_statements(["Our volumes rose 18% primarily due to market share gains in the European market."])
    quote="As of December 31, 2025, our market share of the U.S. onshore drilling market was 3.9%, as compared to 4.9% as of December 31, 2024."
    r=watch.share_statements([quote])[0]
    assert watch._share(dict(r,filed="2026-02-02",source="example"))["period"]=="December 31, 2025"


def test_deposit_market_share_counts_unlisted_banks_and_obeys_release_date(tmp_path,monkeypatch):
    from tools import collect_bank_peers as bank
    from market_data import _write_csv
    _write_csv(tmp_path/"universe.csv",["ticker","cik"],[dict(ticker="ABC",cik="12")])
    profile=dict(ticker="ABC",cik="12",cert="24",state="NY")
    _write_csv(tmp_path/"fdic_profiles.csv",list(profile),[profile])
    monkeypatch.setattr("filing_window.bounds",lambda asof=None:("2025-01-01","2025-12-31"))
    def request(url):
        meta=dict(total=3,index=dict(name="sod_release",createTimestamp="2025-09-15T00:00:00Z"))
        rows=[{"data":dict(YEAR=2025,ID=str(i),STALPBR=state,CERT=cert,DEPSUMBR=val,NAMEFULL="Bank")} for i,(state,cert,val) in
              enumerate([("NY",24,20),("NY",33,60),("CT",33,20)])]
        from urllib.parse import parse_qs,urlsplit
        take=int(parse_qs(urlsplit(url).query)["limit"][0])
        return json.dumps(dict(meta=meta,totals=dict(DEPSUMBR=100),data=rows[:take]))
    monkeypatch.setattr(bank,"get",request)
    assert bank.deposit_shares(tmp_path)==(1,2)
    result=watch.deposit_shares(tmp_path,"12",date(2025,10,1))
    assert [(r["area"],r["value"]) for r in result]==[("ALL","20%"),("NY","25%")]
    assert "CERT%3A24" in result[0]["source"] and "CERT%3A24" not in result[0]["denominator_source"]
    assert watch.deposit_shares(tmp_path,"12",date(2025,9,10))==[]
