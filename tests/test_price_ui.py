"""Exercise the nonblocking quote path with an isolated browser and known as-of dates."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import pytest

playwright = pytest.importorskip("playwright.sync_api")
WEB = Path(__file__).resolve().parents[1] / "web"


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_quote_poll_and_quarter_basis(width, height):
    last_year = date.today().year - 1
    fiscal_end = f"{last_year}-09-28"
    trading_day = f"{last_year}-09-26"
    accounting_date = f"{last_year}-06-29"
    row = {
        "date": fiscal_end, "currency": "USD", "revenue": 100, "per": None, "psr": None,
        "per_status": "당시 공개된 순이익은 적자", "psr_status": "매출 미공시",
        "pbr_status": "보통주 자본 미확인", "roic_status": "기초 투하자본 미확인",
        "valuation_status": "분기 종가 조회 대기",
    }
    snapshot = {
        "ticker": "TEST", "name": "Test Co", "kind": "보통주", "fundamentals": [row],
        "prices": {"state": "queued", "status": "Yahoo 시세 조회 대기", "history": []},
        "research": {"summary": "가격 조회와 별도로 표시되는 회사 소개"}, "collection": {"status": "done"},
    }
    ready = deepcopy(snapshot)
    proxy_note = "비상장 B주를 A주 종가로 환산한 추정치"
    tax_note = "공시 실효세율 105% 적용"
    share_url = "https://www.sec.gov/Archives/edgar/data/1234/report.htm"
    ready["metadata"] = {"class_basis_source":"https://www.sec.gov/Archives/edgar/data/1234/charter.htm"}
    ready["fundamentals"][0].update(quarter_close=14, price_date=trading_day, market_cap=14000,
                                    fundamentals_date=accounting_date, per=4, psr=2,
                                    per_status="", psr_status="", valuation_status=proxy_note,
                                    shares_source=share_url,shares_date=accounting_date,
                                    roic=7.2,roic_status=tax_note)
    ready["prices"] = {
        "state": "ready", "status": "시세 조회 완료", "quote": {"price": 16, "date": fiscal_end},
        "history": [{"date": trading_day, "close": 14}, {"date": f"{last_year}-09-30", "close": 16}],
    }
    retry = deepcopy(snapshot)
    retry["fundamentals"][0]["per_status"] = "분기 말 거래일 종가 없음"
    retry["prices"].update(state="retry", status="Yahoo 요청 한도", retry_at=(datetime.now(timezone.utc)
                           + timedelta(seconds=3)).isoformat())
    companion = deepcopy(ready)
    companion["prices"]["pending_companions"] = ["TEST.B"]
    other = dict(deepcopy(ready), ticker="NEXT", name="Next Co")
    other["prices"]["history"]=[{"date":"2025-09-29","close":14},{"date":"2025-09-30","close":16},{"date":"2025-10-01","close":90}]
    other["prices"]["partial_session"]="2025-10-01"
    current_day = f"{last_year}-11-19"
    capital_day = f"{last_year}-03-30"
    other["current_valuation"] = {
        "price_date": current_day, "quarter_close": 16, "market_cap": 16000, "currency": "EUR",
        "fundamentals_date": fiscal_end, "fundamentals_filed": f"{last_year}-11-01",
        "pbr_fundamentals_date": capital_day, "pbr": 1.28, "pbr_denominator": 10000,
        "per": 6.4, "per_denominator": 2000, "per_basis": "보통주 귀속 이익 기준",
        "per_method":"reported_annual", "per_start":f"{last_year-1}-09-29", "per_fundamentals_date":fiscal_end,
        "per_fundamentals_source":share_url, "per_fundamentals_filed":f"{last_year}-11-01",
        "per_quarter_sum":2500, "per_quarter_sum_multiple":5.12, "per_quarter_sources":[share_url],
        "psr": .256, "psr_denominator": 50000, "psr_method":"annual_ytd_bridge", "fx_rate": 1.25, "fx_date": current_day,
        "psr_fundamentals_date":accounting_date,
    }
    revised = deepcopy(other)
    revised["current_valuation"].update(per=None, per_denominator=-200, per_status="최근 4분기 순손실 · 적자",
                                         per_method="reported_twelve_months", per_quarter_sum=-200, per_quarter_sum_multiple=None,
                                         valuation_status=proxy_note, class_basis_source=share_url)
    revised["fundamentals"][0]["per_review"] = {"reference": 2500, "method": "공시 분기 대조", "sources": [share_url]}
    polled = []
    allow_poll = False
    errors = []
    with playwright.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except playwright.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium is not installed for Playwright")
            raise
        page = browser.new_page(viewport={"width": width, "height": height})

        def route(request):
            parsed = urlsplit(request.request.url)
            path = parsed.path
            if path == "/api/company/TEST":
                if parsed.query:
                    assert parsed.query == "cached=1"
                    payload = snapshot
                    if allow_poll:
                        polled.append(parsed.query)
                        payload = [retry, companion, ready][min(len(polled), 3) - 1]
                else:
                    payload = snapshot
                request.fulfill(json=payload)
            elif path == "/api/company/NEXT":
                request.fulfill(json=revised if parsed.query else other)
            elif path == "/api/company/NEXT/refresh":
                request.fulfill(json={"status":"queued"})
            elif path == "/api/search":
                request.fulfill(json={"items":[{"ticker":"NEXT","name":"Next Co"}]})
            elif path == "/api/status":
                request.fulfill(json={"collection": {"total": 1}})
            elif path.endswith("/chat"):
                request.fulfill(json={"messages": []})
            elif path.endswith("/industry-research") or path.endswith("/forecast"):
                request.fulfill(json={})
            elif path in ["/", "/style.css", "/app.js", "/plots.js", "/workbench.js"]:
                request.fulfill(path=WEB / (path.lstrip("/") or "index.html"))
            else:
                request.abort()

        page.route("http://127.0.0.1:18907/**", route)
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            page.goto("http://127.0.0.1:18907/?ticker=TEST")
            playwright.expect(page.locator("#summary")).to_contain_text("별도로")
            assert "조회 대기" in page.locator("#quote").inner_text()
            page.locator('[data-metric="roic"]').click()
            assert "기초 투하자본 미확인" in page.locator("#main-plot").inner_text()
            page.locator('[data-metric="per"]').click()
            assert page.locator("#metric-value").inner_text()=="—"
            page.locator("#financial-table").click()
            assert "당시 공개된 순이익은 적자" in page.locator("dialog").inner_text()
            allow_poll = True
            page.wait_for_function("document.querySelector('#quote').innerText.includes('한국 시간')")
            assert '한국 시간' in page.locator('dialog').inner_text()
            page.wait_for_function("document.querySelector('#quote').innerText.includes('TEST.B')")
            page.wait_for_function("document.querySelector('#quote .price-num') && !document.querySelector('#quote').innerText.includes('TEST.B')")
            assert len(polled) == 3
            text = page.locator("dialog").inner_text()
            assert all(v in text for v in [trading_day, "14,000", accounting_date, "4배",proxy_note])
            assert page.locator('dialog').get_by_role('link',name='발행주식수 '+accounting_date+' ↗').get_attribute('href') == share_url
            page.locator("#close-dialog").click()
            assert "종가 미확인" in page.locator("#metric-title").inner_text()
            page.locator('[data-metric="roic"]').click()
            assert tax_note in page.locator('#metric-date').inner_text()
            page.locator('#financial-table').click()
            assert tax_note in page.locator('dialog').inner_text()
            page.locator('#close-dialog').click()
            page.locator('[data-metric="price"]').click()
            assert page.locator("#main-plot .marker").count() == 1
            assert trading_day in page.locator("#main-plot .marker title").text_content()
            grouped = page.evaluate("insiderQuarters().flatMap(row => row.valuations)")
            assert any(v["date"] == trading_day and v["per"] == 4 and v["psr"] == 2 for v in grouped)
            page.locator("#search").fill("NEXT")
            page.get_by_role("option", name="NEXT Next Co").click()
            playwright.expect(page.locator("#company-name")).to_have_text("Next Co")
            assert page.locator("#valuation-basis").is_hidden()
            page.locator('[data-metric="per"]').click()
            assert page.locator("#metric-title").inner_text() == "NEXT · 최신 확인 종가 기준 · PER"
            assert page.locator("#metric-value").inner_text() == "6.4배"
            assert all(s in page.locator("#metric-date").inner_text() for s in [current_day, fiscal_end, "16.00 USD"])
            assert all(s in page.locator("#valuation-basis").inner_text() for s in
                       ["16,000 USD", "2,000 EUR", "보통주 귀속 이익 기준", "연간 공시액", "1 EUR = 1.25 USD"])
            assert page.locator("#valuation-basis").get_by_role("link",name="실적 공시 ↗").get_attribute("href")==share_url
            page.locator("#valuation-basis summary", has_text="개별 공시 4분기 단순합").click()
            assert page.locator("#valuation-basis details").get_by_role("link").get_attribute("href")==share_url
            assert "2,500 EUR · 같은 종가 기준 PER 5.12배" in page.locator("#valuation-basis").inner_text()
            assert all(s in page.locator("#quarter-caption").inner_text() for s in [fiscal_end, trading_day, "4배"])
            assert "4배" in page.locator("#main-plot .marker title").text_content()
            page.locator('[data-metric="pbr"]').click()
            assert page.locator("#metric-value").inner_text() == "1.28배"
            assert capital_day in page.locator("#metric-date").inner_text()
            assert "10,000 EUR" in page.locator("#valuation-basis").inner_text()
            assert "개별 공시 4분기 단순합" not in page.locator("#valuation-basis").inner_text()
            page.locator('[data-metric="psr"]').click()
            assert page.locator("#metric-value").inner_text() == "0.26배"
            assert "50,000 EUR" in page.locator("#valuation-basis").inner_text()
            assert "전년도 연간 + 올해 누적 − 전년 동기 누적" in page.locator("#valuation-basis").inner_text()
            assert accounting_date in page.locator("#metric-date").inner_text()
            page.locator('[data-metric="per"]').click()
            page.locator('#quote [data-do="refresh"]').click()
            playwright.expect(page.locator("#metric-value")).to_have_text("적자")
            assert "-200 EUR" in page.locator("#valuation-basis").inner_text()
            assert "공시된 12개월 합계" in page.locator("#valuation-basis").inner_text()
            assert "개별 공시 4분기 단순합" not in page.locator("#valuation-basis").inner_text()
            assert proxy_note in page.locator("#valuation-basis").inner_text()
            assert page.locator("#valuation-basis").get_by_role("link",name="주식 종류 기준 ↗").get_attribute("href") == share_url
            assert "4배" in page.locator("#quarter-caption").inner_text()
            page.locator("#financial-table").click()
            assert "공시 대조 금액 차이 · 2,500 USD" in page.locator("dialog").inner_text()
            assert page.locator("dialog").get_by_role("link",name="대조 공시 1 ↗").get_attribute("href") == share_url
            page.locator("#close-dialog").click()
            page.locator('[data-metric="price_z"]').click()
            assert page.locator("#price-days").input_value()=="20"
            assert "연속 종가" in page.locator("#metric-date").inner_text()
            page.locator("#price-days").fill("1")
            page.locator("#price-window button").click()
            assert "표준편차 0" in page.locator("#quote .quote-stats").inner_text()
            page.locator('[data-metric="price"]').click()
            assert page.locator("#metric-value").inner_text()=="16.00 USD"
            page.locator('[data-metric="sma"]').click()
            assert page.locator("#metric-value").inner_text()=="16.00 USD"
            page.locator("#financial-table").click()
            assert "1거래일 이동평균" in page.locator("dialog").inner_text()
            page.locator("#close-dialog").click()
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.reload()
            playwright.expect(page.locator("#price-days")).to_have_value("1")
            assert not errors, errors
        finally:
            browser.close()


def test_rolling_close_mean_and_population_score():
    from report_render import _launch
    with playwright.sync_playwright() as pw:
        browser=_launch(pw.chromium)
        try:
            page=browser.new_page()
            page.add_script_tag(path=WEB/"plots.js")
            data={"history":[{"date":"2026-11-"+day,"close":close,"adj_close":99} for day,close in
                             [("18",14),("16",10),("17",12),("19",0.1),("20",0.1),("23",0.1),
                              ("24",9),("24",8),("25",2),("26",50),("27",8),("30",40)]],
                  "sessions":{"through":"2026-11-28","excluded":["2026-11-26"],"gaps":["2026-11-19"]},
                  "partial_session":"2026-11-27"}
            rows=page.evaluate("p=>Plots.priceWindows(p,3)",data)
            assert [(r["count"],r["sma"]) for r in rows[:4]]==[(1,None),(2,None),(3,12),(1,None)]
            assert rows[2]["price_z"]==pytest.approx(1.224744871391589)
            assert rows[5]["sma"]==0.1 and rows[5]["price_z"] is None
            assert rows[6]["close"] is None and rows[6]["count"]==0
            assert rows[-1]["date"]=="2026-11-25" and rows[-1]["count"]==1
            assert rows[3]["breakBefore"] and len(rows)==8
            assert page.evaluate("p=>Plots.priceWindows(p,1)[0].price_z",data) is None
            assert page.evaluate("p=>Plots.priceWindows(p,0)",data)==[]
        finally:
            browser.close()
