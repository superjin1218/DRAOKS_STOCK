"""Local HTTP entry points and US equity close times for research reports."""
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    as_of: date | None = None
    regenerate_from: str | None = None


@lru_cache(maxsize=5)
def _calendar(year):
    import exchange_calendars

    return exchange_calendars.get_calendar("NASDAQ", start=f"{year-1}-12-01", end=f"{year+1}-01-31")


def session_close(as_of):
    day = date.fromisoformat(str(as_of))
    if day < date(1971, 2, 8):
        raise ValueError("1971년 2월 8일 이후의 거래일을 선택해 주세요.")
    cal = _calendar(day.year)
    if not cal.is_session(day.isoformat()):
        raise ValueError("기준일은 미국 주식 정규 거래일이어야 합니다.")
    return cal.session_close(day.isoformat()).to_pydatetime()


def completed_session(as_of=None, now=None):
    """Resolve to the most recent closed official session, including early closes."""
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    if as_of is not None:
        day = date.fromisoformat(str(as_of))
        if day > today or session_close(day) > now:
            raise ValueError("정규장이 마감된 거래일만 선택할 수 있습니다.")
        return day
    cal = _calendar(today.year)
    candidate = cal.date_to_session(today.isoformat(), direction="previous")
    if cal.session_close(candidate).to_pydatetime() > now:
        candidate = cal.previous_session(candidate)
    return candidate.date()


@lru_cache(maxsize=32)
def _previous_sessions(year):
    days=[stamp.date().isoformat() for stamp in _calendar(year).sessions]
    return dict(zip(days[1:],days))


def price_sessions(history,partial="",now=None):
    """Mark missing regular sessions so a rolling window never bridges an absent close."""
    cutoff=completed_session(now=now).isoformat()
    previous=None
    gaps,excluded=[],[]
    dates={row["date"] for row in history if isinstance(row.get("date"),str)}
    for day in sorted(dates):
        if day>cutoff or day==partial:
            continue
        expected=None
        if len(day)==10 and day[:4].isascii() and day[:4].isdigit() and day>="1971-02-08":
            expected=_previous_sessions(int(day[:4])).get(day)
        if expected is None:
            excluded.append(day)
            continue
        if previous is not None and previous!=expected:
            gaps.append(day)
        previous=day
    return dict(through=cutoff,gaps=gaps,excluded=excluded)


def install_routes(app, service, lookup):
    @app.get("/api/company/{ticker}/reports")
    def reports(ticker: str):
        return service.listing(lookup(ticker)["ticker"])

    @app.post("/api/company/{ticker}/reports", status_code=202)
    def generate(ticker: str, body: ReportRequest | None = None):
        item = lookup(ticker)
        try:
            as_of = completed_session(body.as_of if body else None)
            return service.submit(item, as_of.isoformat(),regenerate_from=body.regenerate_from if body else None)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/reports/{report_id}")
    def status(report_id: str):
        job = service.status(report_id)
        if job is None:
            raise HTTPException(404, "리포트 작업을 찾을 수 없습니다.")
        return job

    def artifact(report_id, name, media_type, disposition="attachment"):
        path = service.artifact(report_id, name)
        if path is None or not Path(path).is_file():
            raise HTTPException(404, "발행된 리포트 파일을 찾을 수 없습니다.")
        if name.endswith(".pdf"):
            job = service.status(report_id)
            filename = f'{job["ticker"]}_{job["as_of"]}_{name}'
            return FileResponse(path, filename=filename, media_type=media_type, content_disposition_type=disposition)
        return FileResponse(path, media_type=media_type)

    @app.get("/api/reports/{report_id}/html")
    def html(report_id: str):
        return artifact(report_id, "report.html", "text/html")

    @app.get("/api/reports/{report_id}/pdf")
    @app.get("/api/reports/{report_id}/report.pdf")
    def pdf(report_id: str):
        return artifact(report_id, "report.pdf", "application/pdf")

    @app.get("/api/reports/{report_id}/preview")
    def preview(report_id: str):
        return artifact(report_id, "report.pdf", "application/pdf", "inline")

    @app.get("/api/reports/{report_id}/comparison.pdf")
    def comparison(report_id: str):
        return artifact(report_id, "comparison.pdf", "application/pdf")
