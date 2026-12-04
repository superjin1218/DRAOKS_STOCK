import industry_roles
import re
from market_data import _csv, _write_csv, store_segments
from tools.review_reit_portfolios import classify
from tools.filing_exhibits import links
from operating_markets import match


def test_promoted_exchange_listing_keeps_source_backed_product_peers(tmp_path):
    columns = "ticker cik code stage detail date source quote scope".split()
    def role(ticker, cik):
        return dict(ticker=ticker, cik=cik, code="CONS.HOSP.CRUISE", stage="선사 운영", detail="해양 크루즈",
                    date="2025-12-01", source=f"https://www.sec.gov/Archives/edgar/data/{cik}/annual.htm",
                    quote="We operate ocean cruises.", scope="company")
    _write_csv(tmp_path/"filing_verified_roles.csv", columns, [role("CS", "10")])
    _write_csv(tmp_path/"operating_external_roles.csv", columns, [role("OC", "20")])
    roster = [dict(ticker="CS", cik="10", name="Cruise", exchange="NYSE"),
              dict(ticker="OC", cik="20", name="Ocean", exchange="NYSE American")]
    rows = industry_roles.comparable_rows(tmp_path, "10", {}, roster)
    assert [(r["ticker"], r["exchange"], r["scope"]) for r in rows] == [("OC", "NYSE American", "company")]
    assert industry_roles.by_issuer(tmp_path)["20"][0]["quote"] == "We operate ocean cruises."
    _write_csv(tmp_path/"universe.csv", ["ticker","cik","name","exchange"], roster)
    industry_roles.promote_listed_sources(tmp_path)
    industry_roles.promote_listed_sources(tmp_path)
    assert not _csv(tmp_path/"operating_external_roles.csv")
    assert len(_csv(tmp_path/"filing_verified_roles.csv")) == 2
    assert industry_roles.comparable_rows(tmp_path, "10", {}, roster) == rows
    assert industry_roles.direct_peer_links(tmp_path, roster) == {"10":{"OC"}, "20":{"CS"}}


def test_annual_backfill_preserves_fresher_quarterly_breakdown(tmp_path):
    folder = tmp_path/"10"
    def report(end, pct):
        return [dict(name="Cruise", value=100, pct=pct, period=f"2025-01-01 ~ {end}", source="https://example.com/10k")]
    assert store_segments(folder, report("2025-12-31", 70), "2025-12-31", replace_equal=False)
    assert store_segments(folder, report("2026-03-31", 80), "2026-03-31")
    assert not store_segments(folder, report("2025-12-31", 70), "2025-12-31", replace_equal=False)
    assert not store_segments(folder, report("2026-03-31", 50), "2026-03-31", replace_equal=False)
    assert _csv(folder/"segments.csv")[0]["pct"] == "80"


def test_reit_type_requires_owned_property_in_the_filing():
    rules=[("REAL.REIT.LODGING","호텔 부동산",re.compile(r"\bhotels\b",re.I))]
    quote="As of December 31, 2025, we owned 10 hotels in New York."
    assert classify([quote],rules,2026)["REAL.REIT.LODGING"][2] == quote
    assert not classify(["We own mortgage loans secured by hotels.","We may own hotels after foreclosure.",
                         "In 2017 we owned 10 hotels in New York.",
                         "The Company owns equity investments in entities that own hotels."],rules,2026)


def test_filed_exhibit_link_resolves_sec_inline_viewer_in_same_accession():
    base="https://www.sec.gov/Archives/edgar/data/123/000000012326000001"
    page="""<table>
        <tr><td>EX-99.2 Financial statements</td><td><a href="/ix?doc=/Archives/edgar/data/123/000000012326000001/financials.htm">annual</a></td></tr>
        <tr><td>EX-99.3 Financial statements</td><td><a href="/ix?doc=/Archives/edgar/data/456/other/financials.htm">other</a></td></tr>
        </table>"""
    assert [r["url"] for r in links(page,base+"/primary.htm")]==[base+"/financials.htm"]


def test_hosted_food_service_and_carrier_of_last_resort_are_not_hotel_operations():
    assert "CONS.HOSP.HOTEL" not in match("We also operate that hotel’s room service, banquet facilities and employee cafeteria.")
    assert "CONS.HOSP.HOTEL" not in match("We operate under regulatory frameworks that include carrier-of-last-resort obligations.")
