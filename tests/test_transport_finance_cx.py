from pathlib import Path

import pytest

from market_data import _csv, _write_csv
from tools import screen_transport_finance_cx as screen
from tools.review_listed_businesses import FIELDS


DATA = Path(__file__).resolve().parents[1] / "data"


def test_separate_roles_of_diversified_issuers():
    rows = _csv(DATA / "transport_finance_cx_roles.csv")
    by_issuer = {}
    for row in rows:
        by_issuer.setdefault(row["ticker"], {})[row["code"]] = row["quote"]
    assert "transport passengers" in by_issuer["UAL"]["IND.LOG.AIR.PAX"]
    assert "Air Cargo revenues" in by_issuer["UAL"]["IND.LOG.AIR.CARGO"]
    assert "RVs, boats" in by_issuer["MFIN"]["FIN.LEND.RECREATION"]
    assert "home improvement loans" in by_issuer["MFIN"]["FIN.LEND.HOMEIMP"]
    assert "CX operational and managed services" in by_issuer["TTEC"]["IND.BPO.CONTACT"]
    assert "software engineers" in by_issuer["TTEC"]["SOFT.SERV.CXINT"]
    assert "charter" in by_issuer["ALGT"]["IND.LOG.AIR.CHARTER"]
    assert "passenger" in by_issuer["ALGT"]["IND.LOG.AIR.PAX"]


def test_contract_and_software_providers_and_runoff_portfolios():
    roles = {(r["ticker"], r["code"]) for r in _csv(DATA / "transport_finance_cx_roles.csv")}
    for ticker in ("SKYW", "RJET"):
        assert (ticker, "IND.LOG.AIR.REGIONAL") in roles
        assert (ticker, "IND.LOG.AIR.PAX") not in roles
    for ticker in ("EFSI", "RBCAA", "SHBI", "CFFI", "WSBC", "ONEW"):
        assert (ticker, "FIN.LEND.RECREATION") not in roles
    assert ("SHBI", "FIN.LEND.HOMEIMP") in roles
    for ticker in ("FIVN", "NICE", "ZM"):
        assert (ticker, "IND.BPO.CONTACT") not in roles
    for ticker in ("TCOM", "YTRA", "OMAB"):
        assert (ticker, "IND.LOG.AIR.PAX") not in roles


def test_reviewed_roles_match_active_issuer_filings():
    if not (DATA / "filing_research.sqlite3").is_file() or not (DATA.parent / ".cache/filing-research/texts").is_dir():
        pytest.skip("Active SEC filing collection is not installed")
    assert screen.verify(DATA)["roles"] >= 55


def test_inactive_accession_cannot_be_carried_forward(tmp_path, monkeypatch):
    role = _csv(DATA / "transport_finance_cx_roles.csv")[0]
    _write_csv(tmp_path / "transport_finance_cx_roles.csv", FIELDS, [role])
    _write_csv(tmp_path / "transport_finance_cx_taxonomy.csv", ["code"], [{"code": role["code"]}])
    _write_csv(tmp_path / "universe.csv", ["ticker", "cik"], [{"ticker": role["ticker"], "cik": role["cik"]}])
    monkeypatch.setattr(screen, "sources", lambda data: ({}, {}, {}))
    with pytest.raises(ValueError, match="no longer active"):
        screen.verify(tmp_path)
