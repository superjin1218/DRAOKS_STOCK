from io import BytesIO
from pathlib import Path

import pytest

from newspaper_render import NewspaperOverflow, render_newspaper
from report_render import _launch, render_report


def _article():
    return {
        "edition":"newspaper", "ticker":"TEST", "name":"검증 기업", "as_of":"2026-11-19",
        "headline":"수주가 실적이 되는 날은 계약보다 늦다",
        "lead":"최근 분기 판매는 늘었지만, 매출채권 회수 기간은 길어졌다. 다음 분기 현금이 들어오는 시점을 함께 볼 필요가 있다.",
        "paragraphs":["분기보고서는 고객이 제품을 인수할 때 수익을 인식한다고 설명한다. 계약한 물량이 실제 실적이 되는 시기는 공장 가동과 고객의 일정에 달려 있다. " * 3,
                      "제품 가격이 고정된 계약에서도 물류비와 구매 조건이 달라질 수 있다. 공시에 따르면 이번 분기 매출원가에는 운송비가 반영됐다. " * 3,
                      "회사는 영업활동 현금흐름 계산에 채권 변동을 포함했다. 이미 수령한 선수금을 현금 잔액에 다시 더하면 향후 투자를 감당할 자금 규모가 과대해진다. " * 3,
                      "다음 분기에 매출은 늘어도 현금흐름이 개선되지 않으면 회수 지연과 재고 증가를 다시 점검한다. 공급능력은 판매 확정량과 차이가 날 수 있다. " * 3],
        "table":{"title":"출하와 현금 회수","columns":["비교 항목","분기 수치","단위"],
                 "rows":[["매출","1,234.50","백만 달러"],["판매","4.1","GW"],["영업현금","−20.5","백만 달러"]]},
        "sources":[{"title":"거래소 공시","url":"https://www.sec.gov/Archives/example.htm","locator":"주석 12"},
                   {"title":"위험한 주소","url":"javascript:alert(1)"}]}


def _two_page_article():
    article = _article()
    filing = {"title": "분기보고서", "url": "https://www.sec.gov/Archives/filing.htm", "locator": "주석 8"}
    article["page2"] = {
        "title": "점유율과 공시로 읽는 생산 계획",
        "sections": [
            {"title": "경쟁사와 시장점유율", "body": "비교할 시장은 통신 장비용 기판이다. 기업별 출하량 집계 기간이 달라 점유율 산출은 보류했다.",
             "columns": ["비교 대상", "사업 범위"], "rows": [["경쟁사 A", "광통신용 기판"]], "sources": [filing]},
            {"title": "고객 계약과 매출", "body": "최근 공시에 계약 상대방의 실명과 보장 물량은 공개되지 않았다.",
             "sources": [{**filing, "title": "고객 공시 발췌", "locator": "주석 12 고객계약"}]},
            {"title": "주식 수와 잠재 희석", "body": "신주인수권은 만기에 행사되지 않으면 소멸한다.",
             "columns": ["증권", "주식 수", "만기"], "rows": [["전환사채", "125만 주", "2030년"], ["워런트", "30만 주", "2029년"]]},
            {"title": "공장 증설 일정", "body": "완공과 생산 인증 사이에 시차가 있다.",
             "columns": ["투자비", "증설 규모", "완공", "완공 후 생산능력"],
             "rows": [["2,300만 달러", "연 12만 장", "2028년", "연 27만 장"]]}
        ],
        "sources": [{"title": "설비 투자 공시", "url": "https://example.org/capacity"}]
    }
    return article


def test_single_page_pdf_mobile_columns_and_links(tmp_path):
    fitz = pytest.importorskip("fitz")
    pw = pytest.importorskip("playwright.sync_api")
    article = _article()
    article["estimate_note"]="FY 2027 예상 매출 대조. 표시값 집계 A 125,000,000 USD / 대조값 집계 B 180,000,000 USD. 최저값 대비 차이 44%."
    html,pdf = render_report(article,tmp_path)
    assert set(p.name for p in Path(tmp_path).iterdir()) == {"report.html","report.pdf"}
    markup = html.read_text(encoding="utf8")
    assert 'href="report.pdf"' in markup and 'href="javascript:' not in markup
    with fitz.open(stream=pdf.read_bytes(),filetype="pdf") as doc:
        assert len(doc) == 1
        first = doc[0]
        assert abs(first.rect.width - 595.28) < 2 and abs(first.rect.height-841.89) < 2
        rendered = "".join(first.get_text().split())
        for value in [article["headline"], article["lead"], *article["paragraphs"], article["estimate_note"], "1,234.50","−20.5","주석 12"]:
            assert "".join(value.split()) in rendered
        assert first.get_links()[0]["uri"] == article["sources"][0]["url"]
        spans = [s for b in first.get_text("dict")["blocks"] if b.get("lines")
                 for line in b["lines"] for s in line["spans"] if s["text"].strip()]
        assert all(s["size"] >= 9.9 for s in spans)
    with pw.sync_playwright() as driver:
        browser = _launch(driver.chromium)
        try:
            page = browser.new_page(viewport={"width":390,"height":800})
            page.goto(html.resolve().as_uri())
            assert page.locator(".story").evaluate("el=>getComputedStyle(el).columnCount") == "1"
            assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
            page.emulate_media(media="print")
            assert page.locator(".story").evaluate("el=>getComputedStyle(el).columnCount") == "2"
        finally:
            browser.close()


def test_overflow_requests_editorial_retry_without_replacing_artifacts(tmp_path):
    article = _article()
    (tmp_path/"report.html").write_text("issued",encoding="utf8")
    article["paragraphs"] *= 30
    with pytest.raises(NewspaperOverflow, match="줄"):
        render_newspaper(article, tmp_path)
    assert (tmp_path/"report.html").read_text(encoding="utf8") == "issued"
    assert not (tmp_path/"report.pdf").exists()


def test_extra_physical_page_blocks_publication(tmp_path,monkeypatch):
    from playwright.sync_api import Page
    from pypdf import PdfWriter

    stream = BytesIO()
    writer = PdfWriter()
    for _ in range(2):
        writer.add_blank_page(width=595,height=842)
    writer.write(stream)
    monkeypatch.setattr(Page,"pdf",lambda self,**kwargs:stream.getvalue())
    with pytest.raises(NewspaperOverflow, match="2쪽"):
        render_newspaper(_article(),tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_two_page_edition_keeps_data_in_print_and_mobile(tmp_path):
    fitz = pytest.importorskip("fitz")
    pw = pytest.importorskip("playwright.sync_api")
    article = _two_page_article()
    html, pdf = render_report(article, tmp_path)
    with fitz.open(pdf) as doc:
        assert len(doc) == 2
        first, detail = doc[0], doc[1]
        assert article["headline"].replace(" ", "") in "".join(first.get_text().split())
        text = "".join(detail.get_text().split())
        assert article["page2"]["title"].replace(" ", "") in text
        for section in article["page2"]["sections"]:
            expected = [section["title"], section["body"], *section.get("columns", [])]
            for row in section.get("rows", []):
                expected.extend(row)
            assert all("".join(value.split()) in text for value in expected)
        assert text.count("분기보고서") == 1
        assert sorted(link["uri"] for link in detail.get_links()) == [
            "https://example.org/capacity", "https://www.sec.gov/Archives/filing.htm"]
        assert "주석12고객계약" not in text
        for sheet in doc:
            assert abs(sheet.rect.width - 595.28) < 2 and abs(sheet.rect.height - 841.89) < 2
            spans = [s for b in sheet.get_text("dict")["blocks"] for line in b.get("lines", [])
                     for s in line["spans"] if s["text"].strip()]
            assert all(s["size"] >= 9.9 and s["bbox"][3] < sheet.rect.height - 20 for s in spans)
    with pw.sync_playwright() as driver:
        browser = _launch(driver.chromium)
        try:
            page = browser.new_page(viewport={"width": 360, "height": 740})
            page.goto(html.resolve().as_uri())
            page.locator('nav a[href="#filings"]').click()
            assert page.url.endswith("#filings")
            assert page.locator("#filings .detail").count() == 4
            page.locator(".source-details summary").click()
            notes = page.locator(".source-details ol")
            assert notes.is_visible() and notes.locator("li").count() == 2
            assert all(value in notes.inner_text() for value in ["주석 8", "고객 공시 발췌", "주석 12 고객계약"])
            assert page.locator(".story").evaluate("el=>getComputedStyle(el).columnCount") == "1"
            assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
        finally:
            browser.close()


def test_second_page_retry_preserves_first_and_previous_files(tmp_path):
    article = _two_page_article()
    article["page2"]["sections"][-1]["body"] *= 500
    (tmp_path / "report.pdf").write_bytes(b"previous")
    with pytest.raises(NewspaperOverflow, match="2면") as error:
        render_report(article, tmp_path)
    assert error.value.page_number == 2
    assert (tmp_path / "report.pdf").read_bytes() == b"previous"
    assert not (tmp_path / "report.html").exists()


def test_missing_fourth_section_rejected():
    from newspaper_render import _document

    article = _two_page_article()
    article["page2"]["sections"].pop()
    with pytest.raises(ValueError, match="네 항목"):
        _document(article)
def test_market_dateline_checks_the_session_arithmetic_and_filing_date():
    from newspaper_editor import valuation_dateline
    from newspaper_render import _document
    row=dict(quarter_close=77.41,price_date="2026-09-30",per=5076022581.056/3877000,market_cap=5076022581.056,
             currency="USD",per_denominator=3877000,per_start="2025-07-01",per_fundamentals_date="2026-06-30",
             per_fundamentals_filed="2026-08-13",per_fundamentals_source="https://www.sec.gov/filing")
    line=valuation_dateline(dict(as_of="2026-09-30",valuation_as_of=row))
    assert line["multiple"]=="1,309.27배"
    assert not valuation_dateline(dict(as_of="2026-12-02",valuation_as_of=row))
    article=dict(ticker="AXTI",name="AXT",as_of="2026-09-30",headline="기판",lead="실적",paragraphs=["자료"],valuation_dateline=line)
    html=_document(article)
    assert "후행 PER 1,309.27배" in html and "2026-06-30 실적 · 2026-08-13 공시" in html
    assert "후행 PER 1,309.27배" not in _document(dict(article,as_of="2026-12-02"))

