"""Korean equity research for the screen and individually fitted A4 sheets."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from report_render import _launch, _text


class NewspaperOverflow(ValueError):
    """The editor must shorten the article before it is published."""

    def __init__(self, message, page_number=1):
        super().__init__(message)
        self.page_number = page_number


CSS = """
:root{color-scheme:light;--ink:#20231f;--accent:#294a3e;--muted:#4b534a;
 --line:#c9ccc2;--sans:"Noto Sans KR","Malgun Gothic",Arial,sans-serif;
 --serif:"Noto Serif KR",Batang,"바탕",Georgia,serif}
*{box-sizing:border-box}
body{margin:0;background:#eeeee7;color:var(--ink);font:16px/1.65 var(--sans)}
h1,h2,h3,p,ol,figure{margin:0}
a{color:var(--accent);text-underline-offset:.17em}
a:focus-visible{outline:2px solid #9d592c;outline-offset:3px}
.tools{max-width:870px;padding:12px 0 8px;margin:auto;text-align:right;font-size:14px}
.tools a{display:inline-block;padding:4px 12px;border:1px solid #b0bab0;border-radius:3px;
 background:#fff;color:var(--ink);text-decoration:none;font-weight:600}
.tools a+a{margin-left:5px}
.paper{max-width:870px;margin:0 auto 32px;padding:30px clamp(22px,4vw,57px) 36px;
 background:#fffef9;border:1px solid var(--line);box-shadow:0 3px 16px #28382210}
.mast{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;
 border-top:1px solid #283c2d;border-bottom:4px double #283c2d;padding:.6em 0 .5em}
.brand{display:flex;gap:.65em;align-items:baseline;color:var(--accent)}
.wordmark{font:700 2.45em/.95 Georgia,"Times New Roman",serif;letter-spacing:-.065em}
.desk,.dateline{font:600 .82em/1.5 var(--sans)}
.dateline{color:var(--muted);text-align:right;min-width:0;overflow-wrap:anywhere}
.dateline time{display:block;font-weight:400}
.market-line{margin-top:.5em;font:500 .78em/1.5 var(--sans);font-variant-numeric:tabular-nums;color:var(--muted)}
h1{font:800 clamp(28px,4.2vw,43px)/1.23 var(--sans);letter-spacing:-.065em;
 margin:.48em 0 .28em;word-break:keep-all;overflow-wrap:anywhere;text-wrap:pretty}
.lead{font:600 1.15em/1.57 var(--sans);letter-spacing:-.025em;word-break:keep-all;overflow-wrap:anywhere}
.story{column-count:2;column-gap:2.1em;column-rule:1px solid var(--line);
 margin-top:1.15em;font:normal 1em/1.78 var(--serif);text-align:justify;overflow-wrap:anywhere}
.story p{margin-bottom:.7em;orphans:2;widows:2}
.story p:last-child{margin-bottom:0}
.facts{margin-top:1.15em}
.facts figcaption{font:700 .94em/1.4 var(--sans);margin-bottom:.45em;color:var(--accent)}
.table-wrap{max-width:100%;overflow-x:auto}
table{border-collapse:collapse;width:100%;font:normal .88em/1.45 var(--sans);
 font-variant-numeric:tabular-nums;text-align:left}
td,th{padding:.38em .55em;vertical-align:top;border-bottom:1px solid #d5d8cf;overflow-wrap:anywhere}
thead th{border-top:1.6px solid var(--accent);background:#e9ede4;font-weight:650}
tbody th{font-weight:600}
.sources{border-top:1px solid var(--ink);margin-top:1.1em;padding-top:.48em;
 display:grid;grid-template-columns:auto minmax(0,1fr);gap:.85em;color:var(--muted);font:.8em/1.5 var(--sans)}
.sources h2{font:700 1em/1.5 var(--sans);color:var(--ink)}
.sources ol{list-style:none;padding:0}
.sources li{display:inline;overflow-wrap:anywhere}
.sources li+li::before{content:"　·　"}
.sources a{color:inherit}
.print-citations,.print-refs{display:none}
.source-details summary{cursor:pointer;font-weight:600;color:var(--accent)}
.source-details ol{margin-top:.5em}
.source-details li{display:block;margin:.32em 0}
.source-details li+li::before{content:none}
.source-notes{display:block;padding-left:1.7em}
.estimate-note{margin-top:.55em;font:400 1em/1.4 var(--sans);overflow-wrap:anywhere;color:var(--ink)}
.coverage-title{font:800 clamp(25px,3.7vw,36px)/1.25 var(--sans);letter-spacing:-.055em;margin:.58em 0 .36em}
.detail{border-top:1px solid var(--line);padding:.66em 0 .38em;overflow-wrap:anywhere}
.detail h3{font:750 1.13em/1.4 var(--sans);letter-spacing:-.035em;color:var(--accent)}
.detail p{font:normal 1em/1.65 var(--serif);margin-top:.25em}
.detail .facts{margin:.42em 0 .12em}
.detail table th:first-child{width:16%;word-break:keep-all}
.detail thead.generic{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.detail thead.generic+tbody{border-top:1px solid var(--accent)}
.detail .refs{font:500 .8rem/1.3 var(--sans);white-space:normal;letter-spacing:0}
.refs a{margin-left:.4em}
@media(max-width:760px){.tools{padding:7px 10px}.paper{border-left:0;border-right:0;
 padding:16px clamp(17px,5vw,35px) 24px}.story{column-count:1;text-align:left;line-height:1.78}
 .story p+p{text-indent:.9em}.mast{gap:8px}.wordmark{font-size:1.95em}.brand{gap:.45em}
 .desk,.dateline{font-size:.74em}.lead{font-size:1.04em}.sources{display:block}.sources ol{margin-top:.2em}}
@page{size:A4 portrait;margin:0}
@media print{
 *{-webkit-print-color-adjust:exact;print-color-adjust:exact}
 html,body{margin:0;padding:0;background:white}
 .tools{display:none}
 .paper{--body-size:11.2pt;--leading:1.65;--title-size:25pt;--vspace:1em;
  display:block;max-width:none;width:210mm;height:296.7mm;background:white;margin:0;
  padding:10mm 13mm;border:0;box-shadow:none;font-size:var(--body-size)}
 .paper[data-fit="medium"]{--body-size:10.65pt;--leading:1.58;--title-size:24pt;--vspace:.83em}
 .paper[data-fit="compact"]{--body-size:10pt;--leading:1.5;--title-size:22pt;--vspace:.68em}
 .paper+.paper{break-before:page}
 .mast{padding:1.6mm 0 2.3mm;align-items:flex-end}
 .wordmark{font-size:28pt}.desk,.dateline{font-size:10pt}
 h1{font-size:var(--title-size);line-height:1.21;margin:.4em 0 .24em}
 .lead{font-size:1.07em;line-height:1.47}
 .story{column-count:2;column-gap:7mm;margin-top:var(--vspace);text-align:justify;
  line-height:var(--leading)}
 .story p{margin-bottom:.55em}.story p+p{text-indent:0}
 .facts{margin-top:var(--vspace)}.facts figcaption{font-size:10pt}
 table{font-size:10pt;line-height:1.38}.table-wrap{overflow:visible}
 td,th{padding:.26em .5em}
 .sources{display:grid;margin-top:var(--vspace);font-size:10pt;line-height:1.4}
 .sources h2{font-size:10pt}.sources ol{margin:0}
 .source-details,.screen-refs{display:none}
 .print-citations,.print-refs{display:block}
 .print-refs{display:inline}
 .print-citations li{display:inline-block;white-space:nowrap;margin-right:.6em}
 .print-citations li+li::before{content:none}
 .coverage-title{font-size:var(--title-size);margin:.38em 0 .28em}
 .detail{padding:calc(var(--vspace) * .45) 0 calc(var(--vspace) * .3)}
 .detail h3{font-size:1.14em}.detail p{line-height:var(--leading)}
 .detail .facts{margin:.28em 0 .14em}.detail td,.detail th{padding:.17em .45em}
 .detail .refs{font-size:10pt}.coverage .sources{margin-top:.45em}
}
"""


def _source_link(entry, label):
    url = str(entry.get("url") or "")
    try:
        parsed = urlsplit(url)
        if parsed.scheme in ("http", "https") and parsed.hostname and parsed.username is None:
            return f'<a href="{_text(url)}" target="_blank" rel="noopener noreferrer">{label}</a>'
    except ValueError:
        pass
    return label


def _source_list(sources):
    rows = []
    for entry in sources:
        title = _source_link(entry, _text(entry["title"]))
        locator = f' ({_text(entry["locator"])})' if entry.get("locator") else ""
        rows.append(f"<li>{title}{locator}</li>")
    if not rows:
        return ""
    return f'<footer class="sources"><h2>출처</h2><ol>{"".join(rows)}</ol></footer>'


def _table(data, section_id=None):
    if not data or not data.get("rows"):
        return ""
    columns = data.get("columns")
    if not columns or any(len(row) != len(columns) for row in data["rows"]):
        raise ValueError("신문형 리포트 표의 열 수를 확인해 주세요.")
    heading = "".join(f'<th scope="col">{_text(value)}</th>' for value in columns)
    rows = []
    for row in data["rows"]:
        values = "".join(f"<td>{_text(value)}</td>" for value in row[1:])
        rows.append(f'<tr><th scope="row">{_text(row[0])}</th>{values}</tr>')
    label = section_id or 'table-title'
    caption = '' if section_id else f'<figcaption id="{label}">{_text(data["title"])}</figcaption>'
    header_class = ' class="generic"' if section_id and columns in (["항목","내용"],["항목","공시에서 읽은 내용"]) else ''
    return (f'<figure class="facts">{caption}'
            f'<div class="table-wrap"><table aria-labelledby="{label}"><thead{header_class}><tr>{heading}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></figure>')


def _mast(name, ticker, day, folio):
    return (f'<header class="mast"><div class="brand"><b class="wordmark">DRAKOS</b>'
            f'<span class="desk">기업 리서치</span></div><div class="dateline">{name} · {ticker}'
            f'<time datetime="{day}">{day} 기준{folio}</time></div></header>')


def _coverage_sources(groups):
    if not groups:
        return ""
    compact = []
    full = []
    for number, entries in enumerate(groups, 1):
        first = entries[0]
        short_title = first["title"].split(" · ")[0].strip()
        if len(short_title) > 25:
            short_title = short_title[:24].rstrip() + "…"
        printed = _source_link(first, f"[{number}] {_text(short_title)}")
        compact.append(f"<li>{printed}</li>")
        heading = _source_link(first, f'[{number}] {_text(first["title"])}')
        notes = []
        for entry in entries:
            parts = [entry.get("published"), entry["title"] if entry["title"] != first["title"] else "", entry.get("locator")]
            note = " · ".join(_text(part) for part in parts if part)
            if note and note not in notes:
                notes.append(note)
        detail = "".join(f'<span class="source-notes">{note}</span>' for note in notes)
        full.append(f'<li>{heading}{detail}</li>')
    return (f'<footer class="sources"><h2>출처</h2><ol class="print-citations">{"".join(compact)}</ol>'
            f'<details class="source-details"><summary>원문과 공시 위치 ({len(compact)}건)</summary>'
            f'<ol>{"".join(full)}</ol></details></footer>')


def _coverage(page):
    if not isinstance(page, dict) or not isinstance(page.get("sections"), list) or len(page["sections"]) != 4:
        raise ValueError("2면에는 세부 조사 네 항목이 필요합니다.")
    groups = []
    source_numbers = {}

    def number_source(entry):
        url = str(entry.get("url") or "").strip()
        key = (url, "" if url else entry["title"])
        if key not in source_numbers:
            groups.append([])
            source_numbers[key] = len(groups)
        number = source_numbers[key]
        groups[number - 1].append(entry)
        return number

    parts = [f'<h2 class="coverage-title">{_text(page.get("title") or "경쟁 환경과 주요 공시")}</h2>']
    for index, section in enumerate(page["sections"], 1):
        if not isinstance(section, dict) or any(not isinstance(section.get(k),str) or not section[k].strip() for k in ("title","body")):
            raise ValueError(f"2면 {index}번째 항목의 제목과 본문이 필요합니다.")
        section_id = f'detail-{index}'
        numbers = dict.fromkeys(number_source(entry) for entry in section.get("sources", []))
        screen_refs = " ".join(_source_link(groups[n-1][0], f"[{n}]") for n in numbers)
        print_refs = " ".join(f"[{n}]" for n in numbers)
        refs = f'<span class="screen-refs">{screen_refs}</span><span class="print-refs">{print_refs}</span>'
        body = "".join(f'<p>{_text(line)}</p>' for line in section["body"].splitlines() if line.strip())
        parts.append(f'<section class="detail" aria-labelledby="{section_id}"><h3 id="{section_id}">'
                     f'{_text(section["title"])} <span class="refs">{refs}</span></h3>'
                     f'{body}{_table(section, section_id)}</section>')
    for entry in page.get("sources", []):
        number_source(entry)
    return "".join(parts) + _coverage_sources(groups)


def _document(article, fit="normal"):
    ticker, name, day, headline, lead = (_text(article[key]) for key in ("ticker","name","as_of","headline","lead"))
    paragraphs = "".join(f'<p>{_text(value)}</p>' for value in article["paragraphs"] if value)
    note = f'<aside class="estimate-note">{_text(article["estimate_note"])}</aside>' if article.get("estimate_note") else ""
    if not headline.strip() or not lead.strip() or not paragraphs:
        raise ValueError("신문형 리포트의 제목·리드·본문이 필요합니다.")
    two_pages = "page2" in article
    second = ''
    navigation = ''
    if two_pages:
        second = (f'<section class="paper coverage" id="filings" data-fit="{fit}"><div class="ink">'
                  f'{_mast(name,ticker,day," · 2/2면")}{_coverage(article["page2"])}</div></section>')
        navigation = '<a href="#news">기업 분석</a><a href="#filings">세부 조사</a>'
    mast = _mast(name, ticker, day, " · 1/2면" if two_pages else "")
    valuation=article.get("valuation_dateline")
    if valuation and valuation["close"]==article["as_of"]:
        price=_source_link({"url":valuation.get("price_source")},_text(valuation["close"]+" 종가 "+valuation["price"]))
        period=_source_link({"url":valuation["source"]},_text(valuation["start"]+" ~ "+valuation["end"]+" 실적 · "+valuation["filed"]+" 공시"))
        mast+=f'<p class="market-line">{price} · 후행 PER {_text(valuation["multiple"])} · {period}</p>'
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{headline} · {ticker} · {day}</title><style>{CSS}</style></head><body>'
            f'<nav class="tools" aria-label="리포트 탐색">{navigation}<a href="report.pdf" download>PDF 다운로드</a></nav>'
            f'<main><section class="paper" data-fit="{fit}" id="news"><div class="ink">{mast}'
            f'<article><h1>{headline}</h1><p class="lead">{lead}</p>'
            f'<div class="story">{paragraphs}</div>{_table(article.get("table"))}{note}</article>'
            f'{_source_list(article.get("sources",[]))}</div></section>{second}</main></body></html>')


def render_newspaper(article, output_dir):
    """Publish the same copy on web and paper, or return an actionable edit request."""
    from playwright.sync_api import sync_playwright
    from pypdf import PdfReader

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".newspaper-",dir=output_dir) as staging, sync_playwright() as pw:
        staged = Path(staging)
        browser = _launch(pw.chromium)
        try:
            page = browser.new_page(viewport={"width":1000,"height":1200})
            page.emulate_media(media="print")
            page.set_content(_document(article))
            page.evaluate("document.fonts.ready")
            sheets = page.locator(".paper").all()
            for number, sheet in enumerate(sheets, 1):
                for fit in ("normal", "medium", "compact"):
                    spill = sheet.evaluate("""(paper, fit) => {
                        paper.dataset.fit = fit;
                        const css = getComputedStyle(paper);
                        const bottom = paper.getBoundingClientRect().bottom - parseFloat(css.paddingBottom);
                        return Math.max(0, paper.querySelector('.ink').getBoundingClientRect().bottom - bottom);
                    }""", fit)
                    if spill <= .75:
                        break
                else:
                    lines = max(1, round(spill / 20)) * (2 if number == 1 else 1)
                    raise NewspaperOverflow(f"{number}면을 A4 한 쪽에 담으려면 본문을 약 {lines}줄 줄이거나 표·출처를 간결하게 편집해야 합니다.", number)
            (staged/"report.html").write_text(page.content(), encoding="utf-8")
            pdf = page.pdf(print_background=True, prefer_css_page_size=True)
            count = len(PdfReader(BytesIO(pdf)).pages)
            if count != len(sheets):
                raise NewspaperOverflow(f"생성된 PDF 실물은 {count}쪽입니다. A4 {len(sheets)}쪽 구성으로 다시 편집해야 합니다.", len(sheets))
            (staged/"report.pdf").write_bytes(pdf)
        finally:
            browser.close()
        for name in ("report.html","report.pdf"):
            (staged/name).replace(output_dir/name)
    return output_dir/"report.html", output_dir/"report.pdf"
