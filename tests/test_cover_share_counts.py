import pytest
import gzip
import json
import market_data as market
from tools.build_cover_shares import cover_observation


def extract(cover, ticker="EXM", form="10-Q"):
    return cover_observation(cover,ticker,form,"2026-09-30","2026-11-06")


def test_cover_matches_listed_common_and_excludes_warrants_preferred_and_new_ticker():
    cover=["Common stock, $0.01 par valueEXMThe Nasdaq Stock Market",
           "Warrants to purchase a share of common stock EXMW The Nasdaq Stock Market",
           "Depositary Shares, each representing preferred stock EXMP The Nasdaq Stock Market",
           "At October 30, 2026, 4,230,000 outstanding common shares were issued.",
           "As of October 30, 2026, there were 4,230,000 shares of common stock outstanding."]
    assert extract(cover)["shares"]==4_230_000
    assert extract(cover,"EXMW") is None and extract(cover,"EXMP") is None
    assert extract(cover,"NEW") is None
    assert extract(cover+["As of October 30, 2026, there were 57,894 non-voting common shares outstanding."]) is None
    for exchange in ("The New York Stock Exchange","NYSE American LLC"):
        assert extract([cover[0].replace("The Nasdaq Stock Market",exchange),cover[-1]])["shares"]==4_230_000
    assert extract([cover[0].replace("EXM","XEXM"),cover[-1]]) is None


def test_dual_class_requires_issuer_specific_rights_and_all_counts():
    line="As of October 30, 2026, we had 3,000,000 shares of Class A common stock and 1,000,000 shares of Class B common stock outstanding."
    listing="Class A Common Stock, par value $0.001 per share"
    confirmed=extract([listing+"AMPLThe Nasdaq Stock Market",line],"AMPL")
    assert confirmed["scope"]=="converted_ab" and confirmed["shares"]==4_000_000 and confirmed["rights_source"]
    unknown=extract([listing+"EXMThe Nasdaq Stock Market",line])
    assert unknown["scope"]=="unresolved_classes"
    third=line.replace(" outstanding",", and 91,000 shares of Class H common stock outstanding")
    assert extract([listing+"AMPLThe Nasdaq Stock Market",third],"AMPL")["scope"]=="unresolved_classes"
    no_b=extract([listing+"EXMThe Nasdaq Stock Market",line.replace("1,000,000 shares of Class B","no shares of Class B")])
    assert no_b["scope"]=="single" and no_b["shares"]==3_000_000


def test_same_filing_ads_ratio_and_period_expiry(tmp_path):
    records=["American Depositary Shares (ADSs), each representing ten shares of Common Stock EXM The Nasdaq Stock Market",
             "Indicate the number of outstanding shares of each of the issuer's classes of capital or common stock as of the close of the period covered by the Annual Report: 709,308,309."]
    cover=extract(records,form="20-F")
    assert cover["scope"]=="ads" and cover["ordinary_per_quote"]=="10"
    cover.update(ticker="EXM",cik="1",filed="2026-11-06",valid_until="2026-11-10",source="sec-filing")
    sessions=["2026-11-06","2026-11-09","2026-11-11"]
    prices={"history":[{"date":d,"close":20} for d in sessions]}
    model=market._QuarterValuation([],prices,{"valuation_ticker":"EXM","security_kind":"ADR","cover_counts":[cover]},"USD")
    points=[model.calculate(d) for d in sessions]
    assert points[0]["market_cap"] is None and points[2]["market_cap"] is None
    assert points[1]["market_cap"]==pytest.approx(709_308_309/10*20)
    assert points[1]["shares_source"]=="sec-filing" and "ADS" in points[1]["valuation_status"]


def test_disclosed_unit_is_never_read_as_raw_shares():
    for count in ("5,315 million","1,249,171 thousand"):
        text=f"As of October 30, 2026, the registrant had outstanding {count} shares of common stock."
        assert extract(["Common stock EXM Nasdaq Global Market",text]) is None


def test_share_observation_already_reflects_split_before_exchange_effective_date():
    day="2026-09-16"
    cover=dict(shares="9004628",ordinary_per_quote="1",as_of="2026-09-11",filed="2026-09-14",
               valid_until="",scope="single",source="sec",split_adjusted_through="2026-09-14")
    prices={"history":[{"date":day,"close":2}],"splits":{"2026-09-14":1/30}}
    model=market._QuarterValuation([],prices,{"valuation_ticker":"EXM","cover_counts":[cover]},"USD")
    result=model.calculate(day)
    assert result["market_cap"]==18_009_256 and result["shares_date"]=="2026-09-11"


def test_published_cap_needs_same_session_complete_share_scope_and_reported_precision(monkeypatch):
    class Today(market.date):
        @classmethod
        def today(cls):return cls(2026,12,3)
    monkeypatch.setattr(market,"date",Today)
    day="2026-12-02"
    cover=dict(shares="123456",ordinary_per_quote="1",as_of="2025-12-31",filed="2026-04-10",valid_until="",scope="single",source="sec")
    prices={"history":[{"date":day,"close":10.0}]}
    model=market._QuarterValuation([],prices,{"valuation_ticker":"EXM","cover_counts":[cover]},"USD")
    quoted=dict(ticker="EXM",date=day,currency="USD",price=10.0,value=1_235_000,rounding_step=1000,
                source="https://finance.yahoo.com/quote/EXM/")
    assert model.published_cap(day,quoted)["shares_source"]=="sec"
    for changes in (dict(currency="EUR"),dict(price=10.01),dict(date="2026-12-01"),dict(value=1_236_000),
                    dict(ticker="ALT"),dict(rounding_step=None),dict(checked_epoch=1),dict(checked_epoch=market.time.time()+3600)):
        assert model.published_cap(day,{**quoted,**changes}) is None
    cover["scope"]="converted_ab"
    assert model.published_cap(day,quoted) is None


def test_normal_refresh_and_next_period_stop_using_superseded_cover(tmp_path):
    folder=tmp_path/"data"/"1"
    folder.mkdir(parents=True)
    (folder.parent/"universe.csv").write_text("ticker,cik,name,kind\nEXM,1,Example,보통주\n",encoding="utf8")
    cache=tmp_path/".cache"/"filing-research"/"texts"
    cache.mkdir(parents=True)
    filing=dict(form="10-Q",report="2026-09-30",date="2026-11-06",accession="example",url="https://www.sec.gov/Archives/edgar/data/1/1/first.htm")
    lines=["Common stock EXM The Nasdaq Stock Market",
           "As of October 30, 2026, 4,000,000 shares of common stock were outstanding."]
    (cache/"example.json.gz").write_bytes(gzip.compress(json.dumps(lines).encode()))
    market._refresh_listing_cover("EXM","1",folder,[filing])
    market._refresh_listing_cover("EXM","1",folder,[filing])
    assert len(market._csv(folder/"EXM-cover.csv"))==1
    meta={"filings":[dict(form="10-Q",date="2026-11-11")]}
    prices={"history":[{"date":d,"close":5} for d in ("2026-11-09","2026-11-12")]}
    market._valuation_inputs("EXM",meta,prices,folder.parent)
    engine=market._QuarterValuation([],prices,meta,"USD")
    assert engine.calculate("2026-11-09")["market_cap"]==20_000_000
    assert engine.calculate("2026-11-12")["market_cap"] is None


def test_retired_class_is_distinct_from_first_ever_single_class():
    listing="Class A Common Stock, $0.001 per share BRZE The Nasdaq Stock Market"
    cover=[listing,"At September 1, 2026, there were 113,584,427 shares of the registrant's Class A common stock outstanding."]
    after=cover_observation(cover,"BRZE","10-Q","2026-07-31","2026-09-09")
    assert after["scope"]=="retired_b" and "000167623826000013" in after["rights_source"]
    before=cover_observation(cover,"BRZE","10-Q","2025-07-31","2025-09-09")
    assert before["scope"]=="unresolved_classes"
