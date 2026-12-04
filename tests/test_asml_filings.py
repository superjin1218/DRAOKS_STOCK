from datetime import date

import pytest

import asml_filings
import market_data as m


def test_reported_shares_and_book_value_as_known_at_price_date(monkeypatch):
    class SnapshotDate(date):
        @classmethod
        def today(cls):
            return cls(2026,12,3)

    monkeypatch.setattr(m,"date",SnapshotDate)
    points=m.load_company("ASML","937966",m.BASE)["fundamentals"]
    assert len(points)==40
    assert all(p[k] is not None for p in points for k in ("market_cap","per","pbr","psr"))
    latest=points[-1]
    cap=384_100_000*1743.93994140625
    assert latest["market_cap"]==pytest.approx(cap)
    assert latest["shares_date"]==latest["fundamentals_date"]=="2026-06-28"
    assert latest["fundamentals_filed"]=="2026-07-15"
    assert latest["price_date"]=="2026-09-25"
    assert "10만 주" in latest["valuation_status"]
    assert "statutoryinterimreport" in latest["shares_source"]
    assert "financialstatementsusgaa" in latest["fundamentals_source"]
    # EUR millions, four US GAAP quarterly earnings as published before the close.
    earnings=(2124.5+2839.6+2756.7+2917.6)*1e6
    assert latest["per"]==pytest.approx(cap/(1.1403*earnings))
    assert latest["pbr"]==pytest.approx(cap/(1.1403*21_825_400_000))


def test_parse_slide_and_reject_combined_liabilities_and_equity():
    days="Jun 29, Sep 28, Dec 31, Mar 29, Jun 28, (in millions EUR) 2025 2025 2025 2026 2026"
    flow=days+" Total net sales 10.0 20.0 30.0 40.0 50.0 Net income 1.0 2.0 3.0 4.0 5.0"
    spot=days+" Total assets 8.0 8.0 8.0 8.0 8.0 Total liabilities 3.0 3.0 3.0 3.0 3.0 "
    combined="Total liabilities and shareholders’ equity 8.0 8.0 8.0 8.0 8.0"
    def read(equity):
        html=f"<p>ASML US GAAP</p><div>{flow}</div><div>{spot}{equity} {combined}</div>"
        return asml_filings.statements(html,"2026-07-15","official")
    rows=read("Total shareholders’ equity 5.0 5.0 5.0 5.0 5.0")
    assert any(r["metric"]=="equity" and r["value"]==5_000_000 for r in rows)
    assert any(r["metric"]=="revenue" and r["value"]==50_000_000 and
               r["start"]=="2026-03-30" and r["end"]=="2026-06-28" for r in rows)
    assert not any(r["metric"]=="equity" for r in read(""))
    assert not any(r["metric"]=="equity" for r in read("Total shareholders’ equity 9.0 9.0 9.0 9.0 9.0"))


def test_statutory_interim_count_excludes_prior_year_and_eps_averages():
    page=("ASML STATUTORY INTERIM REPORT Issued and Outstanding Shares "
          "Balance at June 29, 2025 (unaudited) 387.4 35.4 "
          "Weighted average number of ordinary shares 384.5 "
          "Balance at June 28, 2026 (unaudited) 384.1 34.9")
    rows=asml_filings.statutory_shares(page,"2026-07-15","official")
    assert [(r["end"],r["metric"],r["value"]) for r in rows]==[("2026-06-28","shares_rounded_100k",384_100_000)]
