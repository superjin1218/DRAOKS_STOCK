from datetime import date
import pytest
import market_data as m
from book_value import BookValues


class SnapshotDate(date):
    @classmethod
    def today(cls):
        return cls(2026,12,3)


@pytest.fixture(autouse=True)
def anchor_snapshot(monkeypatch):
    monkeypatch.setattr(m,"date",SnapshotDate)


def test_apple_split_against_actual_yahoo_closes_and_edgar_cover():
    prices = {"history":[{"date":"2020-06-26","close":88.40750122070312},
                         {"date":"2020-09-25","close":112.27999877929688},
                         {"date":"2020-12-24","close":131.97000122070312}],
              "splits":{"2020-08-31":4},"split_data_from":"2016-12-05"}
    data = m.load_company("AAPL","320193",m.BASE,prices=prices)
    q = {r["date"]:r for r in data["fundamentals"]}
    before, after, next_q = q["2020-06-27"],q["2020-09-26"],q["2020-12-26"]
    # SEC 10-Q covers filed May 1 and July 31 specified pre-split counts.
    assert before["market_cap"] == pytest.approx(4_334_335_000 * 4 * 88.40750122070312)
    assert after["market_cap"] == pytest.approx(4_275_634_000 * 4 * 112.27999877929688)
    assert next_q["market_cap"] == pytest.approx(17_001_802_000 * 131.97000122070312)
    assert before["price_date"]=="2020-06-26" and before["shares_date"]=="2020-04-17"
    assert before["fundamentals_date"]=="2020-03-28" and before["fundamentals_filed"] < before["price_date"]
    assert "000032019320000052" in before["fundamentals_source"]
    assert set(prices)=={"history","splits","split_data_from"}


def test_two_public_classes_and_unlisted_conversion():
    fx_date = "2026-06-30"
    prices = {"history":[{"date":fx_date,"close":46.84}],
              "companions":{"FOXA":{"history":[{"date":fx_date,"close":52.16}]}}}
    obs = [r for r in m._csv(m.BASE/"class_shares.csv") if r["cik"]=="1754301"]
    a = m._QuarterValuation([],prices,{"valuation_ticker":"FOX","class_map":m.CLASS_GROUPS["1754301"],
                               "class_observations":obs},"USD").calculate(fx_date)
    assert a["market_cap"]==pytest.approx(199_481_198*52.16+220_705_117*46.84)
    assert a["valuation_status"]=="클래스별 종가와 발행수 합산"
    prices["companions"]["FOXA"]["history"]=[]
    b=m._QuarterValuation([],prices,{"valuation_ticker":"FOX","class_map":m.CLASS_GROUPS["1754301"],
                          "class_observations":obs},"USD").calculate(fx_date)
    assert b["market_cap"] is None and "FOXA" in b["per_status"] and b["quarter_close"]==46.84
    assert m.companion_tickers("GOOG",m.BASE)==["GOOGL"]
    a_prices={"history":[{"date":"2026-09-30","close":340.74}],
              "companions":{"GOOGL":{"history":[{"date":"2026-09-30","close":344.08}]}}}
    obs=[r for r in m._csv(m.BASE/"class_shares.csv") if r["cik"]=="1652044"]
    g=m._QuarterValuation([],a_prices,{"valuation_ticker":"GOOG","class_map":m.CLASS_GROUPS["1652044"],
                          "class_observations":obs,"unlisted_class_proxy":"비상장 B는 A 가격으로 환산한 추정치"},"USD").calculate("2026-09-30")
    assert g["market_cap"]==pytest.approx((5_868_000_000+835_000_000)*344.08+5_527_000_000*340.74)
    assert "추정" in g["valuation_status"]


def test_suspension_versus_holiday_and_unknown_adr():
    p={"history":[{"date":"2024-03-28","close":21}],"reference_days":["2024-03-28","2024-04-01"]}
    available=m._QuarterValuation([],p,{"security_kind":"ADR"},"EUR").calculate("2024-03-31")
    assert available["quarter_close"]==21 and "ADR" in available["per_status"]
    p["reference_days"].insert(1,"2024-03-29")
    missing=m._QuarterValuation([],p,{},"USD").calculate("2024-03-31")
    assert missing["market_cap"] is None and missing["quarter_close"] is None
    assert "2024-03-29" in missing["valuation_status"]


def test_legacy_csv_keeps_cached_valuations(tmp_path):
    folder=tmp_path/"999"
    folder.mkdir()
    (folder/"fundamentals.csv").write_text("date,revenue,per,pbr,psr,quarter_close,market_cap,price_date\n"
        "2024-03-31,100,10,2,1,20,200,2024-03-28\n",encoding="utf-8")
    point=m.load_company("TEST","999",tmp_path,prices={"history":[]})["fundamentals"][0]
    assert (point["per"],point["market_cap"],point["quarter_close"])==(10.0,200.0,20.0)
    assert point["price_date"]=="2024-03-28" and point["valuation_status"]=="저장된 분기 자료"


def test_inline_cover_rejects_incomplete_and_mixed_dates():
    def item(cls,number,day):
        return (f'<xbrli:context id="c{cls}"><xbrli:instant>{day}</xbrli:instant>'
                f'<xbrldi:explicitMember>us-gaap:CommonClass{cls}Member</xbrldi:explicitMember></xbrli:context>'
                f'<ix:nonFraction name="dei:EntityCommonStockSharesOutstanding" scale="6" contextRef="c{cls}">{number}</ix:nonFraction>')
    f={"url":"https://www.sec.gov/example","date":"2026-05-11"}
    a=item("A",200,"2026-05-06")
    assert m.parse_class_shares(a,f,"1754301") is None
    assert m.parse_class_shares(a+item("B",220,"2026-05-07"),f,"1754301") is None
    valid=m.parse_class_shares(a+item("B",220,"2026-05-06"),f,"1754301")
    assert valid["A"]==200_000_000 and valid["B"]==220_000_000 and valid["as_of"]=="2026-05-06"


def test_filed_full_year_is_ttm_without_a_standalone_fourth_quarter():
    def fact(metric,start,end,filed,amount,unit="USD"):
        return dict(metric=metric,start=start,end=end,filed=filed,value=amount,priority=0,currency=unit,source=filed)
    rows=[fact("income","2023-01-01","2023-12-31","2024-02-15",8),
          fact("revenue","2023-01-01","2023-12-31","2024-02-15",40),
          fact("shares","","2024-01-31","2024-02-15",5,"shares"),
          fact("revenue","2024-01-01","2024-03-31","2024-05-01",11)]
    prices={"history":[{"date":"2024-03-28","close":16}]}
    out=m.financial_rows(rows,prices,{"ordinary_single_class":True})
    assert [r["date"] for r in out]==["2024-03-31"]
    assert (out[0]["per"],out[0]["psr"],out[0]["fundamentals_date"])==(10,2,"2023-12-31")
    assert out[0]["fundamentals_filed"]=="2024-02-15"


def test_pbr_uses_one_confirmed_public_balance_and_expires_it():
    def fact(metric,end,filed,amount):
        return dict(metric=metric,start="",end=end,filed=filed,value=amount,
                    priority=0,currency="USD",source="filing-"+filed)
    records=[fact("equity","2024-12-31","2025-02-15",100),
             fact("preferred","2024-12-31","2025-02-15",20),
             fact("equity","2025-06-30","2025-08-01",170),
             fact("preferred","2025-06-30","2025-10-05",0),
             fact("equity","2025-06-30","2025-10-05",170)]
    book=BookValues(records,"USD")
    older=book.at("2025-09-30","2025-06-30")
    assert older[:4]==(80,"2024-12-31","2025-02-15","filing-2025-02-15")
    assert "2024-12-31" in older[4]
    assert book.at("2025-10-05","2025-06-30")==older
    assert book.at("2025-10-06","2025-06-30")==(
        170,"2025-06-30","2025-10-05","filing-2025-10-05","")
    assert book.at("2027-06-30","2025-06-30")[0] is None
    latest=m.load_company("NFLX","1065280",m.BASE)["fundamentals"][-1]
    assert latest["pbr"]==pytest.approx(latest["market_cap"]/30_152_052_000)
    assert latest["pbr_fundamentals_date"]=="2026-06-30"
    assert "000106528026000212" in latest["pbr_fundamentals_source"]
