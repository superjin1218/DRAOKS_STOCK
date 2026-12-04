from insider_snapshot import activity,reconcile,record_ownership
from market_data import parse_form4


def test_preserve_unaffected_lots_and_hold_ambiguous_amendments():
    a=dict(date="2025-01-01",code="P",security="Stock",kind="nonderiv",direct_indirect="I",shares=1,price=2)
    b=dict(a,direct_indirect="D",shares=5)
    old=dict(rows=[a,b],original="",owner_ids=["1"],accession="a",filed="2025-01-02",form="4")
    amendment=dict(old,rows=[dict(b,shares=9)],original=old["filed"],accession="b",filed="2025-01-05",form="4/A")
    result,pending=reconcile([amendment,old])
    assert not pending and sorted(r["shares"] for r in result)==[1,9]
    unresolved,pending=reconcile([dict(amendment,owner_ids=["2"]),old])
    assert pending==1 and sum(r["review_state"]=="정정 확인 필요" for r in unresolved)==1


def test_derivative_awards_and_primary_fields_are_not_open_market_buys(tmp_path):
    import json
    import sqlite3
    acc="0000000001-26-000001"
    filing=dict(accession=acc,form="4",date="2026-10-02",url="https://www.sec.gov/Archives/edgar/data/1/ownership.xml")
    raw=b"""<ownershipDocument><issuer><issuerCik>0001</issuerCik></issuer><aff10b5One>1</aff10b5One>
        <reportingOwner><reportingOwnerId><rptOwnerName>A</rptOwnerName><rptOwnerCik>12</rptOwnerCik></reportingOwnerId></reportingOwner>
        <derivativeTransaction><securityTitle><value>Option</value></securityTitle><transactionDate><value>2026-10-01</value></transactionDate>
        <transactionCoding><transactionCode>A</transactionCode></transactionCoding><transactionAmounts><transactionShares><value>5</value>
        <footnoteId id="F1"/></transactionShares></transactionAmounts><ownershipNature><directOrIndirectOwnership><value>I</value>
        </directOrIndirectOwnership></ownershipNature></derivativeTransaction><footnotes><footnote id="F1">Director award.</footnote></footnotes></ownershipDocument>"""
    assert parse_form4(raw,filing)["rows"]==[]
    for _ in range(2):record_ownership(tmp_path,"1",filing,raw)
    with sqlite3.connect(tmp_path/"insider_live.sqlite3") as db:
        rows=db.execute("SELECT payload FROM reports").fetchall()
    assert len(rows)==1
    event=json.loads(rows[0][0])["rows"][0]
    assert (event["kind"],event["code"],event["direct_indirect"],event["plan"])==("deriv","A","I",True)
    assert event["footnotes"]==["Director award."]
    history=activity("1",tmp_path,"2026-11-01")
    assert history["total"]==1 and history["purchases"] is None and history["rows"][0]["code"]=="A"


def test_ownership_cutoff_stops_before_first_missing_filing(tmp_path):
    import gzip
    import json
    from tools.build_insider_activity import checked_period
    data=tmp_path/"data";cache=tmp_path/".cache/filing-research/submissions"
    cache.mkdir(parents=True)
    # Old fixed dates keep this test independent of the current quarter.
    sub={"cik":"0001","filings":{"recent":{"form":["4/A","4","8-K"],"accessionNumber":["missing","known","other"],
         "filingDate":["2025-10-09","2025-10-02","2025-10-11"]},"files":[]}}
    (cache/"1.json.gz").write_bytes(gzip.compress(json.dumps(sub).encode()))
    assert checked_period(data,"1",{"known"},"2025-09-30","2025-10-15")==("2025-10-08","2025-10-15",1)
    assert checked_period(data,"1",{"known","missing"},"2025-09-30","2025-10-15")==("2025-10-15","2025-10-15",0)
    assert checked_period(data,"1",{"known"},"2025-09-30","2025-10-15",{"missing":["5"]})==("2025-10-15","2025-10-15",0)
