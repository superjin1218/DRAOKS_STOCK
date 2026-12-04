import csv
from collections import defaultdict
from pathlib import Path

from filing_research import open_store
from peer_passages import aliases,valid_stored_mention
from peer_screen import candidates,ensure


def test_competitor_identity_is_a_capitalized_name_not_a_market_or_customer():
    rows={"1":{"ticker":"POWW","name":"Outdoor Holding Company"},
          "2":{"ticker":"FISI","name":"Financial Institutions, Inc."},
          "3":{"ticker":"MSFT","name":"Microsoft Corporation"},
          "4":{"ticker":"MRK","name":"Merck & Co., Inc."},
          "5":{"ticker":"ABC","name":"Astral Software Inc."}}
    idx=aliases(rows)
    for text,cik in [
        ("We compete with manufacturers of LED components for indoor and outdoor lighting.","1"),
        ("Our competitors include Outdoor Specialty Stores and sporting goods chains.","1"),
        ("We compete with financial institutions, mortgage lenders and credit unions.","2"),
        ("We compete with Financial Institutions as a category of customers.","2"),
        ("We compete with other providers, including their customers such as Microsoft.","3"),
        ("We compete with firms that use astral software to analyze spectra.","5")]:
        assert not valid_stored_mention(text,cik,idx)
    for name,cik in [("Outdoor Holding Company","1"),("Financial Institutions, Inc.","2"),
                     ("Microsoft","3"),("Merck & Co.","4"),("Astral Software","5")]:
        assert valid_stored_mention("Our primary competitors include "+name+" and other providers.",cik,idx)
    assert valid_stored_mention("Our key competitors, focused on different markets, include Microsoft.","3",idx)


def test_cached_false_named_edge_is_rejected_before_rebuild(tmp_path):
    roster=[{"ticker":"PENG","cik":"1616533","name":"Penguin Solutions, Inc."},
            {"ticker":"POWW","cik":"1015383","name":"Outdoor Holding Company"}]
    with (tmp_path/"universe.csv").open("w",encoding="utf8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=roster[0]);w.writeheader();w.writerows(roster)
    with open_store(tmp_path) as db:
        ensure(db)
        db.execute("insert into screened_peers values(?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("1616533","1015383","PENG","POWW","issuer_named",1000,"p","q",
                    "We compete with firms selling indoor and outdoor lighting.","unrelated","competitors","issuer_named_external"))
    assert candidates(tmp_path,"1616533")==[]


def test_peng_active_products_have_filing_support_on_both_sides_and_no_consolidated_median():
    import classification_review
    import industry_roles
    from market_data import _csv
    data=Path(__file__).resolve().parents[1]/"data"
    roster=_csv(data/"universe.csv")
    peers=industry_roles.comparable_rows(data,"1616533",{},roster)
    by_market=defaultdict(set)
    for row in peers:
        assert row["ticker"]!="POWW"
        if row["relation"]!="same_business_role":
            continue
        by_market[row["code"]].add(row["ticker"])
        assert row["scope"]=="product" and not row["include_in_distribution"]
        assert "/1616533/" in row["url"] and f"/{row['cik']}/" in row["other_url"]
        assert row["evidence"] and row["other_quote"]
    assert {"HPE","DELL","SMCI","TSSI"}<=by_market["TECH.INFRA.AIINTEGRATION"]
    assert {"SANM","MU","NLST"}<=by_market["TECH.INFRA.MEMMOD"]
    assert {"LEDS","VSH","AVGO"}<=by_market["SEMI.LEDCOMP"]
    assert any("fully discontinued our Penguin Edge" in x["quote"] for x in classification_review.business_changes(data,"1616533"))
