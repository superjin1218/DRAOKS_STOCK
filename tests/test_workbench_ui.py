"""Browser contract tests for company and industry research, independent of live prices."""
from pathlib import Path
from urllib.parse import urlsplit
import pytest

pw = pytest.importorskip("playwright.sync_api")
WEB = Path(__file__).resolve().parents[1] / "web"
SOURCE = "https://www.sec.gov/Archives/test.htm"


@pytest.mark.parametrize("width", [1440, 390])
def test_research_views(width):
    series_requests = []
    errors = []
    annual = {"metric": "revenue", "period": "FY2027", "frequency": "year", "scope": "company",
              "fiscal_year": 2027, "low": 120, "high": 130, "unit": "currency",
              "currency": "USD", "source": SOURCE, "basis": "GAAP"}
    indicator = {"name": "장비 주문", "id": "orders", "latest": {"value": 98, "date": "2026-09-30"},
                 "mechanism": "신규 장비 수요와 연결", "unit": "지수", "source": SOURCE}
    pack = {
        "businesses": [{"code": "ETCH", "label": "식각", "weight": None, "source": SOURCE}],
        "indicators": [dict(indicator, name=indicator["name"]+str(i)) for i in range(6)],
        "filing_review": {"items": [{"label": "수주잔고", "category": "kpi", "quote": "open orders",
                                     "url": SOURCE, "section": "Item 7"}]},
        "peer_comparison": {"rows": [{"name": "Peer", "metrics": {"per": 10}, "reason": "주력 공정 중복",
                                      "relation":"same_business_role","evidence":"primary filing","other_quote":"peer filing",
                                      "code":"ETCH","market":"식각"}],
                            "distribution": [{"metric": "per", "n": 1, "median": 10, "premium_pct": 20,
                                              "issuer_value": 12, "tickers": ["PEER"]}]},
    }
    snapshot = {"ticker": "TEST", "name": "Test Systems", "research": {},
                "shareholder": {"quarterly": [{"date": "2025-12-31", "dps": 0.2, "currency": "USD",
                                              "metric_status": {"net_payout_yield": "발행 현금 미공시"}}]}}
    with pw.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium is not installed for Playwright")
            raise
        page = browser.new_page(viewport={"width": width, "height": 850})
        requests = []

        def route(rt):
            path = urlsplit(rt.request.url).path
            if path.startswith("/api/"):
                requests.append(path)
            if path == "/" or path in {"/style.css", "/plots.js", "/workbench.js", "/app.js"}:
                return rt.fulfill(path=WEB / (path[1:] or "index.html"))
            if path.endswith("/forecast"):
                assert rt.request.method == "GET"
                if requests.count(path)==1:
                    return rt.fulfill(json={"currency":"USD","collection":{"state":"pending"},"actuals":[]})
                return rt.fulfill(json={"currency":"USD","base_year":2026,"collection":{"state":"ready"},
                    "actuals":[{"year":2026,"revenue":111,"per":10,"source":SOURCE}],
                    "consensus":[{"year":2027,"revenue":125,"forward_per":14,"provider":"Test Research",
                                  "date":"2027-12-31","metric_counts":{"revenue":3},"asof":"2026-11-30",
                                  "asof_kind":"collection","metric_sources":{"revenue":SOURCE},
                                  "price_date":"2026-12-01","ranges":{"revenue":{"low":109,"high":134}},
                                  "metric_comparisons":{"revenue":{"selection":"primary","status":"divergent",
                                    "reason":"동일 통화 추정치 차이","observations":[
                                    {"provider":"First provider","value":125,"currency":"USD","source":SOURCE,"asof":"2026-11-30","selected":True},
                                    {"provider":"Second provider","value":220,"currency":"USD","source":SOURCE,"asof":"2026-11-29","selected":False}]}}},
                                 {"year":2028,"revenue":130,"currency":"EUR","chart_currency":"USD",
                                  "chart_values":{"revenue":143},"chart_fx":{"from":"EUR","to":"USD","rate":1.1,"date":"2026-12-01","source":SOURCE},"forward_per":None,
                                  "metric_status":{"forward_per":"공개 EPS 표본 없음"},"source":SOURCE},
                                 {"year":2029,"currency":"USD","revenue":420,"source":SOURCE,
                                  "metric_comparisons":{"revenue":{"selection":"withheld","status":"unit_unverified",
                                    "reason":"원통화 확인 중","observations":[
                                    {"provider":"First provider","value":420,"currency":"USD","source":SOURCE,"asof":"2026-11-30"},
                                    {"provider":"Second provider","value":1234,"currency":"KRW","source":SOURCE,"asof":"2026-11-29"}]}}}],
                    "quarterly_actuals":[{"year":2026,"quarter":4,"date":"2026-12-31","revenue":27,"source":SOURCE}],
                    "quarterly_consensus":[{"year":2027,"quarter":1,"period_end":"2027-03-31","revenue":29,"source":SOURCE}],
                    "guidance":[annual,dict(annual,frequency="quarter",period="Q1 2027",low=30,high=35),
                                dict(annual,scope="segment",low=20,high=24)]})
            if path == "/api/indicators/orders":
                series_requests.append(path)
                near = {"date": "2026-09-30", "value": 98, "contract": "XX26", "delivery": "2026-11",
                        "url": SOURCE, "underlying": "YY26", "underlying_price": 97, "iv": 13,
                        "iv_basis": "연율 추정", "basis": "검증용 결제"}
                far = dict(near,contract="XX27",delivery="2026-12",value=90)
                return rt.fulfill(json={**indicator, "observations": [near, far], "contracts": [near,far],
                      "calendar_spread":{"date":near["date"],"near":"XX26","next":"XX27","near_value":98,
                                         "next_value":90,"value":8,"unit":"지수"}})
            if path == "/api/search":
                return rt.fulfill(json={"items":[{"ticker":"TEST","name":"Test Systems"}],
                    "industries":[{"code":"ETCH","name":"식각","path":"반도체 › 식각","verified_count":2}]})
            if path == "/api/industries/ETCH":
                return rt.fulfill(json={"code": "ETCH", "name": "식각", "path": "반도체 › 식각",
                    "companies": [{"ticker": "TEST", "name": "Test Systems", "roles":[
                        {"code":"ETCH","label":"식각 공급","scope":"company","stage":"장비 납품","relation":"direct","date":"2026-11-10","source":SOURCE,"quote":"delivers tools"},
                        {"code":"ETCH","label":"프로젝트","stage":"장비 개발","relation":"project","source":SOURCE}]},
                        {"ticker":"SECOND","name":"Second Systems","roles":[{"code":"ETCH","label":"장비 개발","stage":"장비 개발","relation":"project","source":SOURCE}]}], "indicators": [indicator]})
            if path.endswith("/industry-research"):
                return rt.fulfill(json=pack)
            if path == "/api/company/TEST":
                return rt.fulfill(json=snapshot)
            if path == "/api/research-coverage":
                return rt.fulfill(json={"total": 10, "metrics": [{"label": "공시 검토", "count": 6, "definition": "확인한 공시"}]})
            if path == "/api/data-providers":
                return rt.fulfill(json={"items": [{"name": "거래소", "rights": "연구용", "url": SOURCE}]})
            return rt.fulfill(json={})
        page.route("http://127.0.0.1:18908/**", route)
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            origin = "http://127.0.0.1:18908/"
            page.goto(origin)
            assert page.locator(".landing-brand").is_visible()
            assert not page.locator("main").first.is_visible()
            assert not requests
            page.locator("#search").fill("식각")
            page.get_by_role("option").first.wait_for()
            assert "공시 2곳" in page.get_by_role("option").first.inner_text()
            page.locator("#search").press("ArrowDown")
            page.locator("#search").press("Enter")
            pw.expect(page.locator("#industry-name")).to_have_text("식각")
            assert "industry=ETCH" in page.url and "SECOND" in page.locator("#industry-companies").inner_text()
            page.locator("#member-relation").select_option("direct")
            assert "SECOND" not in page.locator("#member-list").inner_text()
            assert "장비 납품" in page.locator("#member-list").inner_text()
            page.locator("#member-list details summary").first.click()
            assert "delivers tools" in page.locator("#member-list").inner_text()
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.go_back()
            assert page.locator(".landing-brand").is_visible()
            page.goto(origin+"?ticker=TEST")
            assert not page.locator("#industry-view").is_visible()
            page.locator("#indicators").scroll_into_view_if_needed()
            page.get_by_text("나머지 1개 지표 보기").wait_for()
            assert not series_requests
            page.locator(".indicator summary").first.click()
            page.get_by_role("button", name="관측 이력 보기").first.click()
            pw.expect(page.locator("dialog #external-plot svg")).to_be_visible()
            pw.expect(page.locator("dialog")).to_contain_text("최근월·차근월 스프레드")
            page.locator("dialog select").select_option(index=1)
            page.get_by_text("계약별 결제·옵션 가격 2건").click()
            assert "연율 추정" in page.locator("dialog").inner_text()
            assert "YY26" in page.locator("dialog").inner_text()
            assert series_requests == ["/api/indicators/orders"]
            page.locator("#close-dialog").click()
            assert "PEER" in page.locator("#peer-content").inner_text()
            assert "동일 세부 제품·서비스" in page.locator("#peer-content").inner_text()
            assert "20 %" in page.locator("#peer-content").inner_text()
            page.get_by_role("button", name="순주주환원율").click()
            assert "발행 현금 미공시" in page.locator("#return-plot").inner_text()
            page.locator("#outlook").scroll_into_view_if_needed()
            page.locator("#forecast-content .forecast-plot").wait_for(timeout=15000)
            assert page.locator(".forecast-plot [data-guidance]").count() == 1
            assert page.locator(".forecast-plot [data-track]").count() == 2
            assert page.locator("#assumption-form").count() == 0
            assert "조회일 2026-11-30" in page.locator("#forecast-content").inner_text()
            assert "130 EUR" in page.locator("#forecast-content").inner_text()
            assert "143 USD" in page.locator("#forecast-content .forecast-plot").text_content()
            assert "애널리스트 3 명" in page.locator("#forecast-content").inner_text()
            checks = page.locator(".provider-check")
            assert checks.count()==2 and "표시값 · First provider · 125 USD" in checks.first.inner_text()
            assert "대조값 · Second provider · 220 USD" in checks.first.inner_text()
            assert "원통화 확인 중" in checks.last.inner_text() and "1,234 KRW" in checks.last.inner_text()
            assert "2026-11-29" in checks.first.inner_text() and checks.first.locator("a").count()==2
            assert "동일 통화 추정치 차이" in page.locator(".forecast-plot [data-point=consensus] title").first.text_content()
            assert page.locator(".forecast-plot [data-point=consensus]").count()==2
            assert "FY 2030" not in page.locator("#forecast-content").inner_text()
            page.get_by_role("button",name="분기",exact=True).click()
            assert "FY 2027 Q1" in page.locator("#forecast-content").inner_text()
            assert not page.locator(".provider-check").count()
            assert "FY 2028" not in page.locator("#forecast-content").inner_text()
            page.locator('[data-metric="per"]').click()
            page.locator('[data-work="forward-shortcut"]').click()
            assert page.locator('[data-work="forecast-frequency"][aria-pressed="true"]').text_content() == "연간"
            assert page.locator('[data-work="forecast-metric"][aria-pressed="true"]').text_content() == "선행 PER"
            assert "공개 EPS 표본 없음" in page.locator("#forecast-content").inner_text()
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.locator("#business-lines a").first.click()
            pw.expect(page.locator("#industry-name")).to_have_text("식각")
            assert not page.locator("#issuer-view").is_visible()
            if width < 760:
                page.locator(".mobile-menu").click()
            page.locator(".industry-nav [data-work=coverage]").click()
            page.get_by_text("확인한 공시").wait_for()
            assert "연구용" in page.locator("dialog").inner_text()
            page.locator("#close-dialog").click()
            page.locator("#industry-companies a").first.click()
            page.locator("#outlook").scroll_into_view_if_needed()
            page.locator("#forecast-content .forecast-plot").wait_for()
            assert page.locator('[data-work="forecast-metric"][aria-pressed="true"]').text_content()=="매출"
            assert not errors, errors
        finally:
            browser.close()
