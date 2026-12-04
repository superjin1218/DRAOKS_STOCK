import pytest

from market_data import _Facts
from roic_filings import balance_debt
from tools.build_roic_statements import balance


def observation(metric, end, value, start="", priority=0):
    return dict(metric=metric, start=start, end=end, filed="2026-02-01",
                currency="USD", value=value, priority=priority, source="SEC")


def facts(rows):
    return _Facts(rows, "2026-02-02", "USD")


def test_current_total_and_noncurrent_reconcile_without_double_counting():
    end = "2025-12-31"
    rows = [observation(k, end, v) for k, v in
            (("debt_current", 5), ("short_borrowings", 2), ("funded_debt_current", 3),
             ("debt_noncurrent", 8))]
    assert facts(rows).debt(end) == 13
    assert facts(rows[1:]).debt(end) == 13
    assert facts(rows[2:]).debt(end) is None
    assert facts([*rows, observation("gross_debt", end, 20)]).debt(end) == 20
    assert facts([observation("debt", end, 30)]).debt(end) is None  # legacy noncurrent GAAP tag
    assert facts([observation("st_debt", end, 0), observation("lt_debt", end, 30)]).debt(end) == 30


def test_exact_current_balance_can_prove_zero_borrowings():
    end = "2025-12-31"
    rows = [observation(k, end, v) for k, v in
            (("current_liabilities", 12), ("payables_accruals_current", 12), ("noncurrent_liabilities", 0))]
    assert facts(rows).debt(end) == 0
    rows[0]["value"] = 13
    assert facts(rows).debt(end) is None


def test_future_filing_checks_currency_scale_and_current_liabilities():
    captions = [("Cash and cash equivalents", 10), ("Total assets", 200),
                ("Accounts payable", 8), ("Current portion of long-term debt", 5),
                ("Total current liabilities", 13), ("Long-term debt", 40), ("Total liabilities", 53)]
    def page(values):
        return "<table>" + "".join(f'<tr><td>{label}</td><td><ix:nonFraction scale="6">{value}</ix:nonFraction></td></tr>'
                                    for label, value in values) + "</table>"
    filing = {"date":"2026-02-01","report":"2025-12-31","url":"https://www.sec.gov/filing"}
    data = [observation("cash",filing["report"],10_000_000), observation("finance_lease_liability",filing["report"],7_000_000)]
    result = balance_debt(page(captions),filing,"789019",data)
    assert result[0]["value"] == 52_000_000
    captions[4] = ("Total current liabilities",15)
    assert not balance_debt(page(captions),filing,"789019",data)


def test_reconciled_filing_custom_caption_and_maturities():
    lines=[("Assets","Total assets",200), ("Payables","Accounts payable",20),
           ("FundAccrual","Restricted advertising fund",10), ("LiabilitiesCurrent","Total current liabilities",30),
           ("LongTermDebtNoncurrent","Long-term debt",25), ("OperatingLeaseLiabilityNoncurrent","Operating leases",15),
           ("Liabilities","Total liabilities",70), ("StockholdersEquity","Stockholders equity",130)]
    proof=balance(lines)
    assert proof["value"]==25 and proof["metric"]=="statement_borrowings_no_current_caption"
    assert balance(lines[:2]+lines[3:]) is None
    assert balance([("Pension","Pension liability",v) if t=="LongTermDebtNoncurrent" else (t,l,v) for t,l,v in lines]) is None


@pytest.mark.parametrize(("tax", "pretax", "expected", "message"), [
    (0, 100, 10, ""),
    (-10, 100, 11, "법인세 혜택"),
    (5, -100, 10.5, "세전손실"),
    (-10, -100, 9, "세전손실"),
    (125, 100, -2.5, "125.0%"),
    (0, 0, None, "세전이익 0"),
    (None, 100, None, "법인세"),
])
def test_full_year_roic_preserves_effective_tax_and_zero_capital(tax, pretax, expected, message):
    end = "2025-12-31"
    rows = [observation(k, d, v) for d, capital in ((end, 200), ("2024-12-31", 0))
            for k, v in (("equity", capital), ("cash", 0), ("gross_debt", 0))]
    for key, value in (("operating_income", 10), ("tax", tax), ("pretax", pretax)):
        if value is not None:
            rows.append(observation(key, end, value, "2025-01-01"))
    result, note = facts(rows).roic(end)
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected)
    assert message in note
