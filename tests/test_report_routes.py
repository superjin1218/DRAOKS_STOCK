from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from report_routes import completed_session, install_routes, price_sessions, session_close


def test_closes_holidays_and_historical_early_close():
    now = datetime(2026, 11, 27, 17, 59, tzinfo=timezone.utc)
    assert completed_session(now=now) == date(2026, 11, 25)
    assert completed_session(now=now.replace(hour=18)) == date(2026, 11, 27)
    assert session_close("2026-11-27") == now.replace(hour=18, minute=0)
    assert completed_session("2026-11-19", now=now) == date(2026, 11, 19)
    for invalid in ["2026-11-21", "2026-11-26", "2026-11-27", "2026-12-02"]:
        with pytest.raises(ValueError):
            completed_session(invalid, now=now)


def test_price_windows_follow_regular_sessions_and_early_closes():
    dates=["2026-11-25","2026-11-26","2026-11-27","2026-11-28","2026-12-01","2026-12-02","1900-01-01",None,2]
    bars=[{"date":day} for day in reversed(dates)]
    sessions=price_sessions(bars,"2026-12-02",datetime(2026,12,2,22,tzinfo=timezone.utc))
    assert sessions=={"through":"2026-12-02","gaps":["2026-12-01"],"excluded":["1900-01-01","2026-11-26","2026-11-28"]}
    before=price_sessions(bars,now=datetime(2026,11,27,17,59,tzinfo=timezone.utc))
    assert before["through"]=="2026-11-25" and not before["gaps"]


def test_report_http_contract(tmp_path):
    sample = {"report_id":"a1","ticker":"FSLR","as_of":"2026-11-19","state":"ready"}
    (tmp_path / "report.html").write_text("<h1>FSLR</h1>", encoding="utf-8")
    (tmp_path / "report.pdf").write_bytes(b"%PDF")
    submitted = []
    def submit(item, as_of, *, regenerate_from=None):
        submitted.append((item["ticker"],as_of,regenerate_from))
        return sample
    service = SimpleNamespace(submit=submit, status=lambda key: sample if key=="a1" else None,
                              listing=lambda ticker: {"latest":sample,"active":None},
                              artifact=lambda key, name: tmp_path/name if key=="a1" else None)
    app = FastAPI()
    install_routes(app,service,lambda symbol: {"ticker":symbol.upper()})
    with TestClient(app) as client:
        assert client.get("/api/company/fslr/reports").json()["latest"] == sample
        assert client.post("/api/company/fslr/reports",json={"as_of":"2026-11-19"}).status_code == 202
        assert client.post("/api/company/fslr/reports",json={"as_of":"invalid"}).status_code == 422
        assert client.post("/api/company/fslr/reports",json={"as_of":"2026-11-21"}).status_code == 422
        assert client.post("/api/company/fslr/reports",json={"as_of":"2026-11-19","regenerate_from":"a1"}).status_code==202
        assert submitted == [("FSLR","2026-11-19",None),("FSLR","2026-11-19","a1")]
        assert client.get("/api/reports/missing").status_code == 404
        assert client.get("/api/reports/a1/html").text == "<h1>FSLR</h1>"
        for suffix in ("pdf","report.pdf"):
            result = client.get("/api/reports/a1/" + suffix)
            assert result.content == b"%PDF" and "FSLR_2026-11-19_report.pdf" in result.headers["content-disposition"]
            assert result.headers["content-disposition"].startswith("attachment")
        preview=client.get("/api/reports/a1/preview")
        assert preview.content==b"%PDF" and preview.headers["content-disposition"].startswith("inline")
        assert client.get("/api/reports/a1/comparison.pdf").status_code == 404
