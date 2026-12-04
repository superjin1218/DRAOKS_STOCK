"""Public Baltic assessment excerpts and the published 512-Gb TLC wafer spot print."""
import csv
from datetime import date, datetime
from pathlib import Path
import re
import sys

from bs4 import BeautifulSoup
import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from indicators import observation

HANDY = "https://www.handybulk.com/baltic-dry-index/"
NAND = "https://www.trendforce.com/price/flash/wafer_spot"
ARCHIVE = ROOT / "data" / "specialist_observations.csv"
AMOUNT = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
DRY_BASIS = {
    "bdi": "Baltic Dry Index · 지수 포인트",
    "cape": "Baltic Capesize 182,000 dwt 5TC · USD/일",
    "panamax": "Baltic Panamax 82,500 dwt 5TC · USD/일",
    "supra": "Baltic Supramax 63,500 dwt 11TC · USD/일",
    "c3": "Baltic C3 Tubarão → Qingdao 철광석 항로 · USD/t",
}


def print_row(key, day, value, source, publisher, **extra):
    row = observation(key, day, str(value).replace(",", ""), url=source, publisher=publisher,
                      basis=DRY_BASIS.get(key, "TrendForce 512Gb TLC 웨이퍼 현물 세션 평균 · USD/die"), **extra)
    if row and row[3] > 0:
        return row


def published_rows(path=ARCHIVE):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for record in csv.DictReader(f):
            row = print_row(record["id"],record["date"],record["value"],record["url"],record["publisher"])
            if row:
                yield row


def daily_freight(html, url=HANDY):
    """Read dated daily recaps. The website masthead and narrative weekly fixtures have different dates."""
    soup = BeautifulSoup(html, "html.parser")
    for label in soup.select(".post-content > p"):
        stamp = label.get_text(" ", strip=True)
        if not re.fullmatch(r"\d{1,2}-[A-Za-z]+-20\d\d", stamp):
            continue
        try:
            day = datetime.strptime(stamp,"%d-%B-%Y").date()
        except ValueError:
            continue
        # Preserve the current 182k Cape and 63.5k Supra specifications throughout this series.
        if day < date(2026, 1, 2):
            continue
        paragraph = label.find_next_sibling()
        if not paragraph or paragraph.name != "p":
            continue
        text = " ".join(paragraph.stripped_strings)
        if not text.startswith("The Baltic Dry Index (BDI)"):
            continue
        # Separate the level from the preceding change and the rate from the vessel index.
        heading, *classes = re.split(r"(?=The Baltic (?:Capesize|Panamax|Supramax|Handysize) Index)",text)
        bdi = re.search(r"(?:to reach|to|at)\s+"+AMOUNT+r"\s+points?\b",heading)
        if bdi:
            yield print_row("bdi",day.isoformat(),bdi[1],url,"HandyBulk · Baltic 일일 시황")
        for segment in classes:
            which = re.match(r"The Baltic (Capesize|Panamax|Supramax) Index",segment)
            if not which:
                continue
            match = re.search(r"average daily (?:earnings|income) for [^.;]{1,150}?\b(?:to|at)\s+\$"+AMOUNT+r"(?=[.\s,]|$)",segment,re.I)
            if match:
                key={"Capesize":"cape","Panamax":"panamax","Supramax":"supra"}[which[1]]
                yield print_row(key,day.isoformat(),match[1],url,"HandyBulk · Baltic 일일 시황")


def nand_spot(html, url=NAND):
    for group in BeautifulSoup(html,"html.parser").select(".price-content"):
        title = group.select_one(".price-title")
        if not title or title.get_text(" ",strip=True) != "Wafer Spot Price":
            continue
        stamp = re.search(r"Last Update\s+(20\d\d-\d\d-\d\d)\s+(\d\d:\d\d)\s*\(GMT\+8\)",group.get_text(" ", strip=True))
        table=group.select_one("table")
        if not stamp or not table:
            continue
        headers=[x.get_text(" ",strip=True) for x in table.select("thead th")]
        if "Session Average" not in headers:
            continue
        col=headers.index("Session Average")
        for row in table.select("tbody tr"):
            cells=[td.get_text(" ",strip=True) for td in row.find_all("td",recursive=False)]
            if len(cells)>col and cells[0]=="512Gb TLC" and re.fullmatch(r"\d+(?:\.\d+)?",cells[col]):
                yield print_row("nand",stamp[1],cells[col],url,"TrendForce",observed_at=stamp[1]+"T"+stamp[2]+"+08:00")


def gpu_prices(content,url):
    soup=BeautifulSoup(content,"lxml")
    keys={"NVIDIA HGX H100":"h100","NVIDIA HGX H200":"h200","NVIDIA HGX B200":"b200"}
    for row in soup.select(".table-grid"):
        title=row.select_one("h3.table-model-name")
        model=keys.get(title.get_text(strip=True)) if title else None
        text=" ".join(row.stripped_strings)
        if not model or not re.search(r"\b8 GPU Count\b",text):continue
        for plan,suffix in (("On-Demand","rent"),("Spot","spot")):
            if plan=="Spot" and model!="h100":continue
            price=re.search(plan+r" Price:\s*\$([\d.]+)\s*/\s*Hour",text)
            if price and float(price[1])>0:
                yield observation(model+suffix,date.today().isoformat(),price[1],url=url,
                    basis=title.get_text(strip=True)+" GPU 8장 인스턴스 · "+plan+" · 가격표 조회일")


def specialist():
    """Emit each observation once. Dated publisher corrections supersede archived copies."""
    rows={(r[0],r[1]):r for r in published_rows()}
    for url,parser in ((HANDY,daily_freight),(NAND,nand_spot),("https://www.coreweave.com/pricing",gpu_prices)):
        try:
            response=requests.get(url,headers={"User-Agent":"DRAKOS/1.0 (local research)"},timeout=(5,15))
            response.raise_for_status()
            for r in parser(response.content,url):
                if r:
                    key=r[0],r[1]
                    # An original table with an explicit 5TC/11TC vessel basis takes precedence over a recap.
                    if key not in rows or "HandyBulk" in rows[key][4] or r[0]=="nand":
                        rows[key]=r
        except requests.RequestException as ex:
            print(f"{url}: {type(ex).__name__} · 보관된 관측값 사용",file=sys.stderr)
    yield from rows.values()
