from market_data import BASE, _Facts, _csv
from shareholder import filed_rows


def fact(start, end, n, filed="2026-10-07", metric="income", priority=0, source=None):
    return dict(start=start, end=end, value=n, filed=filed, metric=metric, priority=priority,
                source=source or filed, currency="USD")


def test_explicit_common_survives_later_parent_and_reconciled_comparatives():
    start, end = "2025-01-01", "2025-12-31"
    rows = [fact(start, end, 20, "2026-02-10", priority=1),
            fact(start, end, 17, "2026-02-11"),
            fact(start, end, 20, "2026-03-09", priority=1),
            fact(start, end, 20, "2026-03-09", metric="cash_income", priority=5),
            fact(start, end, 18, "2026-06-14")]
    for ordered in (rows, rows[::-1]):
        assert _Facts(ordered, "2026-02-10", "USD").trailing_common_income(end) is None
        assert _Facts(ordered, "2026-03-10", "USD").trailing_common_income(end) == 17
        assert _Facts(ordered, "2026-06-14", "USD").trailing_common_income(end) == 18


def test_ttm_requires_four_abutting_full_quarters_on_the_same_basis():
    a = fact("2025-01-01", "2025-03-31", 1)
    b = fact("2025-04-01", "2025-06-30", 2)
    c = fact("2025-07-01", "2025-09-30", 3)
    d = fact("2025-10-01", "2025-12-31", 4)
    def total(items):
        return _Facts(items, "2026-12-01", "USD").trailing_common_income(d["end"])
    assert total([a,b,c,d]) == 10
    assert total([a,dict(b,start="2025-04-02"),c,d]) is None
    assert total([a,dict(b,start="2025-03-31"),c,d]) is None
    assert total([a,b,c,dict(d,priority=1)]) is None
    assert total([a,b,c,dict(d,currency="EUR")]) is None
    mixed = _Facts([a,b,c,dict(d,priority=1)], "2026-12-01", "USD")
    assert mixed.ttm("income", d["end"]) is None


def test_nonadditive_common_allocations_require_reported_quarter_but_use_annual():
    rows = [fact("2025-01-01", "2025-03-31", 11), fact("2025-04-01", "2025-06-30", 5),
            fact("2025-01-01", "2025-06-30", 15), fact("2025-01-01", "2025-09-30", 22),
            fact("2025-01-01", "2025-12-31", 27)]
    book = _Facts(rows, "2026-12-01", "USD")
    assert "2025-12-31" not in book.flow["cash_income"]
    assert book.trailing_common_income("2025-12-31") == 27
    assert _Facts(rows + [fact("2025-10-01","2025-12-31",7)], "2026-12-01", "USD").flow["cash_income"]["2025-12-31"][0] == 7


def test_interim_comparison_bridge_requires_matching_basis_and_revision():
    rows = [fact("2024-01-01", "2024-06-30", 40, "2024-08-01", metric="revenue"),
            fact("2024-01-01", "2024-12-31", 120, "2025-02-01", metric="revenue"),
            fact("2024-01-01", "2024-06-30", 40, "2025-08-01", metric="revenue"),
            fact("2025-01-01", "2025-06-30", 55, "2025-08-01", metric="revenue")]
    def trailing(items):
        return _Facts(items, "2025-10-01", "USD").trailing_detail("revenue","2025-06-30")
    calculated=trailing(rows)
    assert (calculated["value"], calculated["method"], calculated["start"]) == (135, "annual_ytd_bridge", "2024-07-01")
    assert calculated["sources"] == ["2025-08-01", "2025-02-01"]
    assert trailing([*rows[:2],dict(rows[2],value=41),rows[3]]) is None
    assert trailing([*rows[:3],dict(rows[3],priority=2)]) is None
    assert trailing([*rows[:3],dict(rows[3],source="unrelated")]) is None
    qualified = [dict(r, metric="cash_income", priority=5) for r in rows]
    assert _Facts(qualified, "2025-10-01", "USD").trailing_common_income("2025-06-30") == 135
    assert _Facts([dict(r, priority=0) for r in qualified], "2025-10-01", "USD").trailing_common_income("2025-06-30") is None


def test_rolling_window_is_not_an_issuer_labelled_fiscal_year():
    record = fact("2024-07-01", "2025-06-30", 20, metric="revenue")
    end = record["end"]
    assert _Facts([dict(record,fiscal_year_end=False)], "2026-12-01", "USD").trailing_detail("revenue",end)["method"] == "reported_twelve_months"
    assert _Facts([dict(record,fiscal_year_end=True)], "2026-12-01", "USD").trailing_detail("revenue",end)["method"] == "reported_annual"


def test_peng_reports_different_annual_and_standalone_quarter_allocations():
    cik = "1616533"
    rows = _csv(BASE/cik/"facts.csv") + filed_rows(cik, BASE)
    book = _Facts(rows, "2026-12-02", "USD")
    end = "2026-08-28"
    assert book.flow["cash_income"][end][0] == 81_267_000
    assert book.ttm("cash_income", end) == 151_306_000
    assert book.trailing_common_income(end) == 151_088_000
    detail = book.trailing_detail("cash_income", end)
    assert detail["quarter_sum"] == 151_306_000
    assert len(detail["quarter_sources"]) == 4 and any("000161653326000046" in s for s in detail["quarter_sources"])
    assert _Facts(rows, "2026-10-06", "USD").trailing_common_income(end) == 151_088_000
    assert _Facts(rows, "2026-10-05", "USD").trailing_common_income(end) is None
