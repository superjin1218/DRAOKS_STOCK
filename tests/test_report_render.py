from pathlib import Path
from urllib.parse import urlsplit

import pytest

from report_render import _chart, _launch, render_report


def test_chart_labels_round_display_only():
    chart = {"title":"가치", "unit":"달러", "labels":["보수","기준"], "values":[63.682484,157.0416519]}
    html = _chart(chart)
    assert "<b>63.68</b>" in html and "<b>157.04</b>" in html
    assert f'width:{100*chart["values"][0]/chart["values"][1]:.4f}%' in html
    assert "<b>1,340.3</b>" in _chart(dict(chart,unit="백만 달러",values=[1340.251,-402.714]))


def test_web_pdf_share_numbers_and_separate_comparison(tmp_path):
    fitz = pytest.importorskip("fitz")
    pages = [
        {"title": f"재무 검산 {n}", "headline": "매출과 현금 회수를 함께 본다",
         "body": ["수주잔고 환산 <44GW> & 단위 확인"], "columns": ["구분", "금액"],
         "rows": [["매출", f"{9001+n:,}"]],
         "chart": {"title": "영업현금", "unit": "백만 달러", "labels": ["전기", "당기"], "values": [-2, 6]},
         "sources": [{"title": "공시 제12주석", "url": "https://www.sec.gov/Archives/example.htm"},
                     {"title":"잘못된 주소", "url":"javascript:alert(1)"}]}
        for n in range(14)]
    report, pdf = render_report({"ticker": "TEST", "name": "검증 기업", "as_of": "2026-11-19",
                                 "pages": pages, "comparison": dict(pages[0], title="비교 검산")}, tmp_path)
    html = report.read_text(encoding="utf-8")
    assert '&lt;44GW&gt; &amp;' in html and 'href="javascript:' not in html
    assert 'href="comparison.pdf"' in html and 'href="report.pdf"' in html
    with fitz.open(pdf) as doc:
        assert len(doc) == 14
        for i, page in enumerate(doc):
            assert f"{9001+i:,}" in page.get_text()
            assert "공시" in page.get_text() and "비교 검산" not in page.get_text()
            assert page.get_links()
    with fitz.open(tmp_path / "comparison.pdf") as comparison:
        assert len(comparison) == 1 and "비교 검산" in comparison[0].get_text()


@pytest.mark.parametrize("action", ["view","first","date","regenerate"])
def test_company_report_button_and_asof(action):
    pw = pytest.importorskip("playwright.sync_api")
    web = Path(__file__).resolve().parents[1] / "web"
    origin = "http://127.0.0.1:18909"
    job = {"report_id":"abc", "state":"ready", "ticker":"FSLR", "as_of":"2026-11-19"}
    previous = dict(job,report_id="prior")
    requests = []
    polls = []
    with pw.sync_playwright() as driver:
        browser = _launch(driver.chromium)
        try:
            page = browser.new_page(viewport={"width":390, "height":810})
            def route(rt):
                path = urlsplit(rt.request.url).path
                if path == "/" or (web / path[1:]).is_file():
                    return rt.fulfill(path=web / (path[1:] or "index.html"))
                if path == "/api/company/FSLR/reports":
                    if rt.request.method == "POST":
                        requests.append(rt.request.post_data_json)
                        return rt.fulfill(json=dict(job,state="running",phase="review",stage="근거 확인"))
                    return rt.fulfill(json={"latest":previous if action in ("view","regenerate") else None, "active":None})
                if path == "/api/reports/abc":
                    polls.append(path)
                    if len(polls) == 1:
                        return rt.abort("connectionreset")
                    return rt.fulfill(json=job)
                if path in ("/api/reports/abc/html","/api/reports/prior/html"):
                    return rt.fulfill(content_type="text/html", body="<h1>Report</h1>")
                if path == "/api/company/FSLR":
                    return rt.fulfill(json={"ticker":"FSLR","name":"First Solar","research":{}})
                return rt.fulfill(json={})
            page.route(origin+"/**", route)
            page.goto(origin+"/?ticker=FSLR")
            if action=="view":
                page.get_by_role("link", name="PDF 다운로드").wait_for()
                assert page.get_by_role("link", name="PDF 다운로드").get_attribute("href")=="/api/reports/prior/pdf"
                assert page.get_by_role("link", name="PDF 보기").get_attribute("href")=="/api/reports/prior/preview"
                page.get_by_role("button", name="리포트 보기", exact=True).click()
            else:
                if action=="date":
                    page.get_by_role("button", name="기준일 선택").click()
                    page.locator("#report-date").fill("2026-11-19")
                    page.get_by_role("dialog").get_by_role("button",name="리포트 생성").click()
                else:
                    page.get_by_role("button", name="리포트 다시 생성" if action=="regenerate" else "리포트 생성",exact=True).click()
                page.get_by_text("조사 중 · 근거 확인").wait_for()
                assert page.locator('#report-steps [aria-current="step"]').inner_text()=="근거 검증"
                if action=="regenerate":
                    assert page.get_by_role("link",name="PDF 다운로드").get_attribute("href")=="/api/reports/prior/pdf"
            page.wait_for_url(origin+("/api/reports/prior/html" if action=="view" else "/api/reports/abc/html"))
            assert requests=={"view":[],"first":[{}],"regenerate":[{"regenerate_from":"prior"}],"date":[{"as_of":"2026-11-19"}]}[action]
            assert len(polls)==(0 if action=="view" else 2)
        finally:
            browser.close()


def test_active_report_keeps_previous_edition_available():
    pw = pytest.importorskip("playwright.sync_api")
    web = Path(__file__).resolve().parents[1] / "web"
    origin = "http://127.0.0.1:18909"
    previous = {"report_id":"published","state":"ready","ticker":"FSLR","as_of":"2026-11-19"}
    active = dict(previous, report_id="new", state="waiting_auth", as_of="2026-11-20",
                  stage="출처 감사", message="로그인이 필요합니다.")
    with pw.sync_playwright() as driver:
        browser = _launch(driver.chromium)
        try:
            page = browser.new_page()
            def route(rt):
                path = urlsplit(rt.request.url).path
                if path == "/" or (web / path[1:]).is_file():
                    return rt.fulfill(path=web / (path[1:] or "index.html"))
                if path.endswith("/reports"):
                    assert rt.request.method == "GET"
                    return rt.fulfill(json={"latest":previous,"active":active})
                return rt.fulfill(json={})
            page.route(origin+"/**", route)
            page.goto(origin+"/?ticker=FSLR")
            page.get_by_text("Codex 로그인 대기 · 출처 감사").wait_for()
            page.reload()
            page.get_by_text("Codex 로그인 대기 · 출처 감사").wait_for()
            assert page.get_by_role("button", name="Codex 연결 확인").is_visible()
            assert page.get_by_role("link",name="PDF 다운로드").get_attribute("href")=="/api/reports/published/pdf"
            page.get_by_role("button", name="발행 기록 · 기준일").click()
            dialog = page.get_by_role("dialog")
            assert dialog.get_by_role("link",name="PDF 보기").get_attribute("href")=="/api/reports/published/preview"
            dialog.get_by_role("button", name="닫기").click()
            page.get_by_role("button", name="리포트 보기").click()
            page.wait_for_url(origin+"/api/reports/published/html")
        finally:
            browser.close()
