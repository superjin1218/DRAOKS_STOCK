"""Print the web edition of an issuer report to an offline, linked Korean PDF."""
from html import escape
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit


CSS = """
:root{color-scheme:light;--ink:#1c2e28;--green:#1d6552;--muted:#52655c;--line:#ccd6cd}
*{box-sizing:border-box}
html{scroll-behavior:smooth;scroll-padding-top:64px}
body{margin:0;color:var(--ink);background:#edf1ec;font-family:Inter,"Malgun Gothic","Apple SD Gothic Neo",Arial,sans-serif;line-height:1.65}
a{color:var(--green);text-underline-offset:.18em}
a:focus-visible,summary:focus-visible{outline:3px solid #d29231;outline-offset:3px}
.top{background:#183c32;color:white;position:sticky;z-index:2;top:0}
.top>div{max-width:1100px;margin:auto;display:flex;align-items:center;gap:16px;padding:10px 22px;font-size:14px}
.top strong{font-family:Georgia,serif;letter-spacing:.035em;font-size:21px;margin-right:auto}
.top a{color:white;white-space:nowrap}
.layout{max-width:1100px;margin:24px auto 60px;display:grid;grid-template-columns:195px minmax(0,1fr);gap:24px;padding:0 18px}
.toc{align-self:start;position:sticky;top:72px;font-size:13px}
.toc summary{font-weight:700;cursor:pointer;margin-bottom:8px}
.toc ol{padding-left:1.85em;margin:.25em 0}
.toc li{padding:3px 0}
.toc a{color:var(--muted);text-decoration:none}
.toc a:hover{text-decoration:underline}
main{min-width:0}
.sheet,.appendix{background:white;margin:0 0 22px;border:1px solid var(--line);padding:clamp(20px,4.5vw,54px);box-shadow:0 3px 14px #26382b08}
.sheet{--base:16px;font-size:var(--base)}
.mast,.foot{display:flex;align-items:center;justify-content:space-between;gap:12px;color:var(--muted);font-size:.72em;font-weight:600;letter-spacing:.04em}
.mast{border-bottom:2px solid var(--green);padding-bottom:.8em}
.mast span:last-child,.foot span:last-child{text-align:right}
.mast strong{color:var(--green);font-family:Georgia,serif;font-size:1.35em;letter-spacing:.035em}
.kicker{font-weight:700;color:var(--green);margin:1.9em 0 .6em;font-size:.88em}
h1,h2,h3,p,figure,ol{margin:0}
.headline{font-family:"Malgun Gothic","Apple SD Gothic Neo",sans-serif;font-size:1.84em;letter-spacing:-.045em;line-height:1.38;text-wrap:pretty;word-break:keep-all;overflow-wrap:anywhere;margin:0 0 .8em}
.first .headline{font-size:2.02em}
.prose p{margin:.75em 0;word-break:keep-all;overflow-wrap:anywhere;font-size:1em}
.table-scroll{overflow-x:auto;margin:1.25em 0}
table{width:100%;border-collapse:collapse;text-align:left;font-size:.84em;line-height:1.55;font-variant-numeric:tabular-nums}
th,td{padding:.64em .72em;vertical-align:top;border-bottom:1px solid #d8e0d9;overflow-wrap:anywhere}
thead th{background:#e5eee8;border-top:1.6px solid var(--green);color:#254c3e;font-weight:700}
tbody th{font-weight:650}
tbody tr:nth-child(even){background:#f7f9f6}
.foot{border-top:1px solid var(--line);padding-top:.8em;margin-top:2em;font-size:.72em}
.sources{font-size:.76em;margin-top:1.1em;color:var(--muted)}
.sources summary,.appendix summary{cursor:pointer;font-weight:700;color:var(--green)}
.sources ul{margin:.35em 0 0;padding-left:1.3em}
.sources li{margin:.18em 0;overflow-wrap:anywhere}
.sources small{font-size:1em}
.sources blockquote{border-left:2px solid var(--line);margin:.2em 0 .5em;padding-left:.6em}
.appendix{font-size:14px}
.appendix h2{font-size:1.35em}
.appendix h3{font-size:1.08em;margin:1em 0 .35em}
.appendix article+article{border-top:1px solid var(--line);margin-top:1em}
figure{margin:1.35em 0;padding:1em 1.2em;background:#f1f5ef;font-size:.85em}
figcaption{font-weight:700;margin-bottom:.5em}
.bar-row{display:grid;grid-template-columns:minmax(4em,22%) 1fr minmax(4em,18%);gap:.6em;align-items:center;margin:.35em 0}
.bar-track{height:.8em;position:relative;border-bottom:1px solid #dce6dc}
.bar-track i{display:block;position:absolute;top:0;bottom:0;background:#438871}
.bar-row b{font-size:.95em;text-align:right;font-variant-numeric:tabular-nums}
@media(max-width:760px){.layout{display:block;margin:14px auto;padding:0 10px}.toc{position:static;margin:0 10px 12px}.toc ol{columns:2}.sheet{--base:15px}.sheet,.appendix{padding:22px 16px}.headline,.first .headline{font-size:1.6em}.top>div{gap:9px;padding:8px 13px;font-size:12px}.top strong{font-size:17px}.mast{align-items:flex-end}.kicker{margin-top:1.3em}}
@page{size:A4 portrait;margin:0}
@media print{
 html,body{margin:0;padding:0;background:white;scroll-behavior:auto}
 *{-webkit-print-color-adjust:exact;print-color-adjust:exact}
 .layout,main{display:block;max-width:none;margin:0;padding:0}
 .top,.toc,.appendix,.sources blockquote,.web-only{display:none!important}
 .sheet{--base:15.4px;display:flex;flex-direction:column;width:210mm;height:296.7mm;margin:0;border:0;box-shadow:none;padding:13mm 16mm 10mm;break-after:page}
 .sheet:last-of-type{break-after:auto}
 .page-core{flex:none}
 .foot{margin-top:auto}
 .kicker{margin-top:1.65em}
 .sources{margin-top:.9em}
 .sources li{margin:0}
 .sources summary{list-style:none}
 .sources a{color:#334e40}
 .table-scroll{overflow:visible}
 .headline{font-size:1.84em}
}
"""


def _text(value):
    return escape(str(value if value is not None else ""))


def _sources(entries):
    items = []
    for source in entries:
        url = str(source.get("url") or "")
        try:
            parsed = urlsplit(url)
            external = parsed.scheme in ("http", "https") and bool(parsed.hostname) and not parsed.username
        except ValueError:
            external = False
        title = _text(source.get("title") or url)
        title = f'<a href="{_text(url)}" target="_blank" rel="noopener noreferrer">{title}</a>' if external else title
        locator = " · ".join(_text(source[k]) for k in ("locator", "published") if source.get(k))
        quote = f'<blockquote>{_text(source["quote"])}</blockquote>' if source.get("quote") else ""
        items.append(f'<li>{title} <small>{locator}</small>{quote}</li>')
    if not items:
        return ""
    return f'<details class="sources"><summary>근거와 출처 ({len(items)})</summary><ul>{"".join(items)}</ul></details>'


def _chart(chart):
    if not chart:
        return ""
    values = chart["values"]
    labels = chart["labels"]
    if len(values) != len(labels) or not values or not all(isinstance(v, (int, float)) and isfinite(v) for v in values):
        raise ValueError("차트의 레이블과 유한한 값이 일치해야 합니다.")
    low, high = min(0, min(values)), max(0, max(values))
    span = high - low or 1
    unit = str(chart.get("unit") or "")
    number_format = ",.5g"
    if unit in {"달러", "주당 달러", "USD", "USD/share"}:
        number_format = ",.2f"
    elif unit.startswith(("백만", "십억", "천 달러")):
        number_format = ",.1f"
    bars = []
    for label, value in zip(labels, values):
        left = (min(value, 0) - low) * 100 / span
        width = abs(value) * 100 / span
        color = "#ac6749" if value < 0 else "#438871"
        bars.append(f'<div class="bar-row"><span>{_text(label)}</span><span class="bar-track" aria-hidden="true">'
                    f'<i style="left:{left:.4f}%;width:{width:.4f}%;background:{color}"></i></span>'
                    f'<b>{format(value,number_format)}</b></div>')
    caption_unit = f' ({_text(unit)})' if unit else ""
    return f'<figure><figcaption>{_text(chart["title"])}{caption_unit}</figcaption>{"".join(bars)}</figure>'


def _content(page):
    body = "".join(f"<p>{_text(p)}</p>" for p in page.get("body", []) if p)
    columns, rows = page.get("columns", []), page.get("rows", [])
    table = ""
    if columns and rows:
        if any(len(row) != len(columns) for row in rows):
            raise ValueError(f'{page["title"]} 표의 열 수를 확인해 주세요.')
        head = "".join(f'<th scope="col">{_text(col)}</th>' for col in columns)
        cells = []
        for row in rows:
            values = "".join(f"<td>{_text(value)}</td>" for value in row[1:])
            cells.append(f'<tr><th scope="row">{_text(row[0])}</th>{values}</tr>')
        table = (f'<div class="table-scroll" tabindex="0" role="region" aria-label="{_text(page["title"])} 표">'
                 f'<table><thead><tr>{head}</tr></thead><tbody>{"".join(cells)}</tbody></table></div>')
    return f'<div class="prose">{body}</div>{table}{_chart(page.get("chart"))}{_sources(page.get("sources", []))}'


def _appendix(title, pages, download=False):
    if not pages:
        return ""
    articles = []
    for page in pages:
        articles.append(f'<article><h3>{_text(page["title"])}</h3><p>{_text(page.get("headline",""))}</p>{_content(page)}</article>')
    link = ' <a href="comparison.pdf" download>비교표 PDF</a>' if download else ""
    return f'<div class="appendix"><details><summary>{title}</summary>{link}{"".join(articles)}</details></div>'


def _document(spec, pages, comparison=False):
    ticker, name, as_of = (_text(spec[key]) for key in ("ticker", "name", "as_of"))
    title = f'{name} ({ticker}) · {"원본 비교" if comparison else "투자 리포트"}'
    sheets = []
    contents = []
    for i, page in enumerate(pages, 1):
        subject = _text(page["title"])
        heading = "h1" if i == 1 else "h2"
        headline = _text(page.get("headline") or page["title"])
        contents.append(f'<li><a href="#p{i}">{subject}</a></li>')
        sheets.append(f'<section id="p{i}" class="sheet {"first" if i == 1 else ""}">'
                      f'<div class="page-core"><div class="mast"><span><strong>DRAKOS</strong>　기업 리서치</span>'
                      f'<span>{ticker}　·　{as_of}</span></div><p class="kicker">{subject}</p>'
                      f'<{heading} class="headline">{headline}</{heading}>{_content(page)}</div>'
                      f'<footer class="foot"><span>{name}　·　{ticker}</span><span>{i:02} / {len(pages):02}</span></footer></section>')
    appendix = ""
    if not comparison:
        appendix = _appendix("한화솔루션 원본 리포트 비교", _page_list(spec.get("comparison")), True)
        appendix += _appendix("조사·검증 근거", _page_list(spec.get("audit_trail")))
    pdf = "comparison.pdf" if comparison else "report.pdf"
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · {as_of}</title>'
            f'<style>{CSS}</style></head><body><header class="top"><div><strong>DRAKOS</strong>'
            f'<span>{ticker} · {as_of}</span><a href="{pdf}" download>PDF 다운로드</a></div></header>'
            f'<div class="layout"><nav class="toc" aria-label="목차"><details open><summary>목차</summary>'
            f'<ol>{"".join(contents)}</ol></details></nav><main>{"".join(sheets)}{appendix}</main></div></body></html>')


def _page_list(value):
    if not value:
        return []
    return [value] if isinstance(value, dict) else value


def _launch(chromium):
    from playwright.sync_api import Error
    errors = []
    for channel in ("msedge", "chrome", None):
        try:
            return chromium.launch(channel=channel, headless=True)
        except Error as exc:
            errors.append(str(exc).splitlines()[0])
    raise RuntimeError("리포트 PDF에 사용할 Edge 또는 Chrome을 열 수 없습니다. " + " / ".join(errors))


def render_report(spec, output_dir):
    """Publish files only after all pages have passed the A4 layout check."""
    if spec.get("edition") == "newspaper":
        from newspaper_render import render_newspaper
        return render_newspaper(spec, output_dir)
    from playwright.sync_api import sync_playwright
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    editions = {"report": spec["pages"]}
    if spec.get("comparison"):
        editions["comparison"] = _page_list(spec["comparison"])
    if not editions["report"]:
        raise ValueError("리포트 본문이 비어 있습니다.")
    with TemporaryDirectory(prefix=".print-", dir=directory) as staging, sync_playwright() as pw:
        stage = Path(staging)
        browser = _launch(pw.chromium)
        try:
            page = browser.new_page()
            page.emulate_media(media="print")
            for name, content in editions.items():
                html = _document(spec, content, name == "comparison")
                (stage / f"{name}.html").write_text(html, encoding="utf-8")
                page.set_content(html)
                page.evaluate("document.fonts.ready")
                overflows = page.evaluate("""() => {
                    const overflow = [];
                    for (const sheet of document.querySelectorAll('.sheet')) {
                        sheet.querySelectorAll('details').forEach(el => el.open = true);
                        const core = sheet.querySelector('.page-core'), foot = sheet.querySelector('.foot');
                        const room = () => sheet.clientHeight - parseFloat(getComputedStyle(sheet).paddingTop)
                            - parseFloat(getComputedStyle(sheet).paddingBottom) - foot.offsetHeight - 14;
                        let size = parseFloat(getComputedStyle(sheet).fontSize);
                        while (core.offsetHeight > room() && size > 12.1) {
                            size -= .4;
                            sheet.style.setProperty('--base', size+'px');
                        }
                        if (core.offsetHeight > room()) overflow.push(sheet.id);
                    }
                    return overflow;
                }""")
                if overflows:
                    raise ValueError(f'인쇄 영역을 벗어난 페이지가 있습니다 ({name} {", ".join(overflows)}).')
                page.pdf(path=stage / f"{name}.pdf", print_background=True, prefer_css_page_size=True,
                         display_header_footer=False)
        finally:
            browser.close()
        for file in stage.iterdir():
            file.replace(directory / file.name)
    return directory / "report.html", directory / "report.pdf"
