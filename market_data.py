"""Local issuer CSVs, SEC filings, Nasdaq securities and Yahoo price history."""
import bisect
import csv
import hashlib
import io
import json
import math
import os
import re
import tempfile
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from lxml import etree


NASDAQ = "https://www.nasdaqtrader.com/dynamic/symdir/nasdaqlisted.txt"
OTHER_LISTED = "https://www.nasdaqtrader.com/dynamic/symdir/otherlisted.txt"
MAP = "https://www.sec.gov/files/company_tickers_exchange.json"
NYSE_DIRECTORY = "https://www.nyse.com/api/quotes/filter"
SEC = "https://data.sec.gov"
ARCHIVE = "https://www.sec.gov/Archives/edgar/data"
BASE = Path(__file__).resolve().parent / "data"
_lock = threading.Lock()
_last_request = 0.0
_blocked_until = {}


def _get(url):
    global _last_request
    host=urlparse(url).hostname
    with _lock:
        if _blocked_until.get(host,0)>time.monotonic():
            raise requests.RequestException("자료 제공처의 요청 제한 대기 중입니다.")
        time.sleep(max(0, .2 - (time.monotonic() - _last_request)))
        _last_request = time.monotonic()
    headers = {"User-Agent": os.environ.get("SEC_USER_AGENT", "NasdaqResearch/1.0 (personal local research)")}
    response = requests.get(url, headers=headers, timeout=(6, 30))
    if response.status_code in {403,429}:
        retry=_num(response.headers.get("Retry-After"))
        with _lock:
            _blocked_until[host]=time.monotonic()+max(600,retry or 0)
    response.raise_for_status()
    return response.content


def _csv(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        out.write(content)
    try:
        # Windows readers can briefly deny replacement while they load the prior snapshot.
        for attempt in range(9):
            try:
                os.replace(temp, path)
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 8:
                    raise
                time.sleep(min(.05 * 2**attempt, .5))
    finally:
        temp.unlink(missing_ok=True)


def _csv_bytes(fields, rows):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


def _write_csv(path, fields, rows):
    _atomic(path,_csv_bytes(fields,rows))


def _ticker(symbol):
    symbol = str(symbol).upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,14}", symbol):
        raise ValueError("유효한 티커가 필요합니다.")
    return symbol


def _cik(value):
    if not re.fullmatch(r"[0-9]{1,10}", str(value or "")) or not int(value):
        raise ValueError("발행사 CIK 매핑을 기다리는 중입니다.")
    return str(int(value))


def _dir(ticker, cik, data_dir):
    return Path(data_dir) / (_cik(cik) if cik else _ticker(ticker))


def _sec_symbol(ticker):
    return ticker.upper().replace(".","-").replace("/","-")


def sec_submission_matches(sub,ticker,cik,data_dir=BASE):
    if _cik(sub.get("cik")) != _cik(cik):
        return False
    registered = {_sec_symbol(s) for s in sub.get("tickers",[])}
    if _sec_symbol(ticker) in registered:
        return True
    # SEC submissions can still list the former symbol on the first trading day.
    return any(r["ticker"]==ticker and r["cik"]==_cik(cik) and _sec_symbol(r["former_ticker"]) in registered
               for r in _csv(Path(data_dir)/"listing_symbol_changes.csv"))


_EXCHANGE_CODES = {"N":"NYSE", "A":"NYSE American"}
_NON_EQUITY = re.compile(
    r"\b(?:warrants?|preferred|preference|debentures?|units?|rights?|notes?|bonds?|"
    r"pfd|prf|pref|ETNs?|ADW)\b|\blimited partnership\b|limited partner interests?|"
    r"asset.backed trust securities certificates", re.I)
_ADR = re.compile(r"American Deposi(?:ta|to)ry|\bAD[RS]s?\b", re.I)
_SHARE_DESCRIPTION = re.compile(
    r"\s+(?:(?:Class|Series) [A-Z0-9]+\s+)?(?:New\s+)?(?:Common (?:Stock|Shares?)|Ordinary Shares?|"
    r"American Deposi(?:ta|to)ry|Sponsored AD[RS]|AD[RS]s?\b|Shares? of Beneficial Interest|"
    r"(?:New York|NY) Registry Shares?|(?:Subordinate|Limited) Voting Shares?)\b", re.I)


def parse_universe(raw, mapping, *, fund_ciks=(), bdc_ciks=None, fund_symbols=(), descriptions=None, audit=None):
    """Parse either official file. Membership follows the primary listing, not SEC exchange labels."""
    result = []
    if bdc_ciks is None:
        bdc_ciks={r["cik"] for r in _csv(BASE/"bdc_issuers.csv")}
    fields = csv.DictReader(io.StringIO(raw), delimiter="|")
    other = "Exchange" in (fields.fieldnames or [])
    symbol_field = "CQS Symbol" if other else "Symbol"
    required = {symbol_field,"Security Name","Test Issue","ETF"} | ({"ACT Symbol"} if other else set())
    if not required.issubset(fields.fieldnames or []):
        raise ValueError("상장 목록의 필수 열이 없습니다.")
    descriptions = descriptions or {}
    for row in fields:
        if next(iter(row.values())).startswith("File Creation Time:"):
            continue
        exchange = _EXCHANGE_CODES.get(row["Exchange"]) if other else "Nasdaq"
        ticker = str(row[symbol_field] or "").strip()
        name = str(row["Security Name"] or "").strip()
        if not ticker or not name or row["Test Issue"] not in {"N","Y"} or row["ETF"] not in {"N","Y"}:
            raise ValueError("손상된 상장 목록 행을 확인했습니다.")
        reason = ""
        if not exchange:
            reason = "other_exchange"
        elif row["Test Issue"] == "Y":
            reason = "test"
        elif row["ETF"] == "Y" or row.get("NextShares") == "Y":
            reason = "exchange_traded_product"
        cik = str(mapping.get(ticker) or mapping.get(_sec_symbol(ticker)) or "")
        description = descriptions.get(ticker, "")
        if other:
            # Many NYSE common shares have no instrument suffix at all (e.g. Visa).
            security = name
            display_name = _SHARE_DESCRIPTION.split(name,maxsplit=1)[0].rstrip(", ") or name
            if display_name != name and re.search(r"\b(?:inc|ltd|corp|corporation|LLC|bank|company|plc)\.?$",display_name,re.I):
                security = name[len(display_name):]
        else:
            display_name, sep, security = name.rpartition(" - ")
            if not sep:
                display_name = security
        adr = bool(_ADR.search(security) or _ADR.search(description))
        is_fund = cik in fund_ciks or ticker in fund_symbols or security.lower()=="closed end fund"
        if not reason and is_fund and cik not in bdc_ciks:
            reason = "closed_end_fund"
        if not reason:
            # Foreign-company ADRs may represent local preferred shares. U.S. preferred-share
            # depositary receipts lack an ADR listing and remain preferred instruments.
            if other and ("$" in row["ACT Symbol"] or re.search(r"\.(?:WS?|R|U)(?:\.|$)",row["ACT Symbol"])):
                reason = "non_common_security"
            elif not adr and (_NON_EQUITY.search(security) or
                    (other and re.search(r"\b(?:PFD|PRF|PREF)\b.+\d|\d.+\b(?:PFD|PRF|PREF)\b",description))):
                reason = "non_common_security"
            elif re.search(r"warrants?|\b(?:units?|rights?|ADW)\b", security, re.I):
                reason = "non_common_security"
            elif not other and security.lower()=="depositary shares" and not adr:
                reason = "non_common_security"
        if audit is not None:
            audit.append(dict(ticker=ticker,name=name,exchange=exchange or row.get("Exchange"),cik=cik,
                              decision=reason or "included"))
        if reason:
            continue
        result.append(dict(ticker=_ticker(ticker),name=display_name.strip(),kind="ADR" if adr else "보통주",
                           cik=cik,exchange=exchange))
    if len(result) < 1:
        raise ValueError("상장 종목 목록을 읽지 못했습니다.")
    return result


def _nyse_instruments(kind):
    response = requests.post(NYSE_DIRECTORY,json={"instrumentType":kind,"pageNumber":1,
        "sortColumn":"NORMALIZED_TICKER","sortOrder":"ASC","maxResultsPerPage":20000,"filterToken":""},
        timeout=(6,30))
    response.raise_for_status()
    rows = response.json()
    if not rows or len(rows)!=int(rows[0]["total"]):
        raise ValueError("NYSE 증권 유형 목록이 불완전합니다.")
    return {r["normalizedTicker"]:r["instrumentName"] for r in rows}


def _fund_register(section,filename,cache):
    # These annual registers are independent of the daily primary listings.
    today = date.today()
    year = today.year if today.month>=6 else today.year-1
    for vintage in (year,year-1):
        file = f"{filename}-{vintage}.csv"
        path = cache/file
        try:
            data = path.read_bytes() if path.is_file() else _get(f"https://www.sec.gov/files/investment/data/other/{section}/{file}")
        except requests.RequestException:
            if vintage < year:
                raise
            continue
        rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig",errors="replace")))
        result = {_cik(r["CIK"]) for r in rows if r.get("CIK")}
        if not result:
            raise ValueError("SEC 펀드 등록 자료가 비었습니다.")
        if not path.is_file():
            _atomic(path,data)
        return result


def fetch_universe(data_dir=BASE, *, audit=None):
    data_dir = Path(data_dir)
    raws = [_get(url).decode("utf-8-sig") for url in (NASDAQ,OTHER_LISTED)]
    stamps = []
    for raw,symbol_column in zip(raws,("Symbol","CQS Symbol")):
        if symbol_column not in raw.splitlines()[0].split("|"):
            raise ValueError("거래소별 상장 목록 헤더가 일치하지 않습니다.")
        trailer = re.fullmatch(r"File Creation Time:\s*(\d{8})\d{2}:\d{2}\|*",raw.rstrip().splitlines()[-1])
        if not trailer:
            raise ValueError("거래소 파일 완료 시각이 누락됐습니다.")
        stamps.append(trailer.group(1))
    if stamps[0]!=stamps[1]:
        raise ValueError("거래소 종목 목록의 기준일이 서로 다릅니다.")
    mapping = {}
    conflicted = set()
    try:
        lookup = json.loads(_get(MAP))
        for cik,_,symbol,venue in lookup["data"]:
            if symbol and venue in ("Nasdaq","NYSE","NYSE American","NYSE MKT","AMEX","TXSE"):
                key = _sec_symbol(symbol)
                if key in mapping and mapping[key]!=_cik(cik):
                    conflicted.add(key)
                mapping[key] = _cik(cik)
        for key in conflicted:
            mapping.pop(key,None)
    except (requests.RequestException,ValueError,KeyError):
        pass
    # Use cached issuer identities only when the listing name still matches. A ticker can be reused.
    previous = {r["ticker"]:r for r in _csv(data_dir/"universe.csv") if r.get("cik")}
    for change in _csv(data_dir/"listing_symbol_changes.csv"):
        previous.setdefault(change["ticker"],change)
    cache = data_dir.parent/".cache"/"listing-registers"
    bdc = _fund_register("business-development-company-report","business-development-company",cache)
    bdc.update(r["cik"] for r in _csv(data_dir/"bdc_issuers.csv"))
    funds = _fund_register("closed-end-fund-information","closed-end-investment-company",cache)
    nyse = _nyse_instruments("EQUITY")
    closed_end = _nyse_instruments("CLOSED_END_FUND")
    # Recover only unchanged listing identities before applying issuer-specific fund exceptions.
    for raw in raws:
        for row in csv.DictReader(io.StringIO(raw),delimiter="|"):
            ticker = row.get("Symbol") or row.get("CQS Symbol")
            prior = previous.get(ticker)
            if prior and _sec_symbol(ticker) not in mapping and _sec_symbol(ticker) not in conflicted:
                name = str(row.get("Security Name") or "")
                old = prior["name"].lower()
                if name.lower()==old or name.lower().startswith(old+" ") or name.lower().startswith(old+","):
                    mapping[ticker]=prior["cik"]
    result = [r for raw in raws for r in parse_universe(raw,mapping,bdc_ciks=bdc,fund_ciks=funds,
                    descriptions=nyse,fund_symbols=closed_end,audit=audit)]
    if len({r["ticker"] for r in result})!=len(result) or {r["exchange"] for r in result}!={"Nasdaq",*_EXCHANGE_CODES.values()}:
        raise ValueError("공식 목록에 중복 티커가 있거나 거래소가 누락됐습니다.")
    return sorted(result,key=lambda r:r["ticker"])


def store_screener_quotes(items, catalog, data_dir, observed_at):
    quotes = []
    for item in items:
        symbol = str(item.get("symbol") or "").strip().upper().replace("/", ".")
        sale = str(item.get("lastsale") or "")
        price = _num(sale[1:].replace(",", "")) if sale.startswith("$") else None
        if symbol in catalog and price is not None and math.isfinite(price) and price > 0:
            quotes.append(dict(ticker=symbol, price=price, observed_at=observed_at,
                               source="https://www.nasdaq.com" + (item.get("url") or "/market-activity/stocks")))
    if quotes:
        _write_csv(Path(data_dir)/"listing_quotes.csv", ("ticker","price","observed_at","source"), quotes)


@lru_cache(maxsize=2)
def _listing_quotes(path, mtime):
    return {r["ticker"]: {**r, "price":float(r["price"])} for r in _csv(path)}


@lru_cache(maxsize=4)
def _issuer_listing_records(path, mtime, roster, version):
    identities={r["ticker"]:r["cik"] for r in _csv(roster)}
    result=defaultdict(list)
    for row in _csv(path):
        if identities.get(row["ticker"])==row.get("cik"):
            result[row["ticker"]].append(row)
    return dict(result)


def listing_records(data_dir,name):
    path=Path(data_dir)/name
    roster=Path(data_dir)/"universe.csv"
    return _issuer_listing_records(path,path.stat().st_mtime_ns,roster,roster.stat().st_mtime_ns) if path.is_file() and roster.is_file() else {}


def listing_changes(data_dir):
    return {ticker:rows[-1] for ticker,rows in listing_records(data_dir,"listing_symbol_changes.csv").items()}


def fetch_industries(universe,data_dir=BASE):
    """Refresh the exchange's broad classifications independently of company filings."""
    catalog = {r["ticker"]: r for r in universe}
    labels = _csv(Path(data_dir) / "nasdaq_industries.csv")
    sectors = {r["sector"].strip(): r["sector_ko"] for r in labels}
    industries = {r["industry"].strip(): r["industry_ko"] for r in labels}
    feed = json.loads(_get("https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=0&download=true"))
    store_screener_quotes(feed["data"]["rows"], catalog, data_dir, datetime.now(timezone.utc).isoformat(timespec="seconds"))
    rows = []
    for item in feed["data"]["rows"]:
        symbol = str(item.get("symbol") or "").strip().upper()
        ticker = symbol if symbol in catalog else symbol.replace("/",".")
        sector = (item.get("sector") or "").strip()
        industry = (item.get("industry") or "").strip()
        if ticker in catalog and sector and industry:
            rows.append(dict(ticker=ticker, cik=catalog[ticker]["cik"], sector=sector, industry=industry,
                             sector_ko=sectors.get(sector, sector), industry_ko=industries.get(industry, industry),
                             source=f"https://www.nasdaq.com/market-activity/stocks/{symbol.lower()}",
                             date=date.today().isoformat()))
    return rows


TAGS = {
    "revenue": "RevenueFromContractWithCustomerExcludingAssessedTax Revenues SalesRevenueNet Revenue RevenueFromContractWithCustomerIncludingAssessedTax",
    "operating_income": "OperatingIncomeLoss ProfitLossFromOperatingActivities",
    "income": "NetIncomeLossAvailableToCommonStockholdersBasic NetIncomeLoss ProfitLossAttributableToOwnersOfParent",
    "tax": "IncomeTaxExpenseBenefit IncomeTaxExpenseContinuingOperations",
    "pretax": "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments ProfitLossBeforeTax",
    "after_tax_continuing": "IncomeLossFromContinuingOperationsIncludingPortionAttributableToNoncontrollingInterest ProfitLossFromContinuingOperations",
    "equity": "StockholdersEquity EquityAttributableToOwnersOfParent",
    "total_equity": "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest Equity",
    "preferred": "PreferredStockValue",
    "cash": "CashAndCashEquivalentsAtCarryingValue CashAndCashEquivalents",
    "gross_debt": "DebtAndCapitalLeaseObligations Borrowings",
    "combined_borrowings": "DebtLongtermAndShorttermCombinedAmount",
    "debt_noncurrent": "LongTermDebtAndCapitalLeaseObligations LongTermDebtAndFinanceLeaseObligationsNoncurrent LongTermDebtNoncurrent LongtermBorrowings",
    "debt_current": "DebtCurrent CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings",
    "short_borrowings": "ShortTermBorrowings ShorttermBorrowings",
    "funded_debt_including_maturities": "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities",
    "funded_debt_current": "LongTermDebtAndCapitalLeaseObligationsCurrent CurrentPortionOfLongtermBorrowings",
    "current_lt": "LongTermDebtCurrent",
    "liabilities": "Liabilities",
    "current_liabilities": "LiabilitiesCurrent CurrentLiabilities",
    "noncurrent_liabilities": "LiabilitiesNoncurrent NoncurrentLiabilities",
    "payables_accruals_current": "AccountsPayableAndAccruedLiabilitiesCurrent",
    "trade_payables": "AccountsPayableCurrent",
    "accrued_current": "AccruedLiabilitiesCurrent",
    "other_current": "OtherLiabilitiesCurrent",
    "contract_current": "ContractWithCustomerLiabilityCurrent DeferredRevenueCurrent",
    "employee_current": "EmployeeRelatedLiabilitiesCurrent",
    "tax_payable_current": "AccruedIncomeTaxesCurrent",
    "commercial_paper": "CommercialPaper",
    "finance_lease_liability": "FinanceLeaseLiability",
    "other_noncurrent": "OtherLiabilitiesNoncurrent",
    "deferred_tax_noncurrent": "DeferredIncomeTaxLiabilitiesNet DeferredTaxLiabilitiesNoncurrent",
    "contract_noncurrent": "ContractWithCustomerLiabilityNoncurrent DeferredRevenueNoncurrent",
    "operating_lease_noncurrent": "OperatingLeaseLiabilityNoncurrent",
    "shares": "EntityCommonStockSharesOutstanding CommonStockSharesOutstanding",
    "split": "StockholdersEquityNoteStockSplitConversionRatio1",
}
from shareholder import TAGS as SHAREHOLDER_TAGS
FLOW = {"revenue","operating_income","income","tax","pretax","after_tax_continuing"} | set(SHAREHOLDER_TAGS)
FACT_FIELDS = "metric start end filed value currency source priority".split()
FUND_FIELDS = ("date revenue operating_income operating_margin per pbr psr roic currency source "
               "quarter_close price_date market_cap shares_date shares_source fx_date fx_rate fx_source fundamentals_date "
               "fundamentals_source fundamentals_filed pbr_fundamentals_date pbr_fundamentals_filed pbr_fundamentals_source valuation_status "
               "per_status pbr_status psr_status roic_status").split()
SEG_FIELDS = "name value pct period source".split()
GOV_FIELDS = "name role value as_of source".split()
TX_FIELDS = "date owner role code shares price amount source".split()
PRICE_FIELDS = "date close adj_close volume".split()
ECB_EURUSD = "https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A"

# Each share class is priced separately. Alphabet's unlisted B converts 1:1 to A.
CLASS_GROUPS = {
    "1652044": {"A":"GOOGL","B":"GOOGL","C":"GOOG"},
    "1754301": {"A":"FOXA","B":"FOX"},
    "1564708": {"A":"NWSA","B":"NWS"},
}
CLASS_BASIS = {
    "1652044":"https://abc.xyz/investor/board-and-governance/certificate-of-incorporation/default.aspx",
    "1754301":"https://www.sec.gov/Archives/edgar/data/1754301/000162828026053960/fox-20260630.htm",
    "1564708":"https://www.sec.gov/Archives/edgar/data/1564708/000156470826000175/R1.htm",
}


def companion_tickers(ticker, data_dir):
    ticker = _ticker(ticker)
    for classes in CLASS_GROUPS.values():
        listed = set(classes.values())
        if ticker in listed:
            return sorted(listed-{ticker})
    return []


@lru_cache(maxsize=8)
def _reference_days(path, mtime, size):
    return sorted({row["date"] for row in _csv(path) if (_num(row.get("close")) or 0)>0})


@lru_cache(maxsize=3)
def _cover_counts(path,mtime):
    import gzip
    result={}
    with gzip.open(path,"rt",encoding="utf-8",newline="") as src:
        for row in csv.DictReader(src):
            result.setdefault((row["ticker"],row["cik"]),[]).append(row)
    return result


@lru_cache(maxsize=4)
def _valuation_roster(path, stamp):
    from collections import Counter
    rows = _csv(path)
    return {r["ticker"]: r for r in rows}, Counter(r["cik"] for r in rows)


def _valuation_inputs(ticker, meta, prices, data_dir):
    ticker = _ticker(ticker)
    base = Path(data_dir)
    meta["valuation_ticker"] = ticker
    meta["market_cap_currency"] = "USD"
    prices["_fx_directory"]=str(data_dir)
    symbols={ticker,*companion_tickers(ticker,base)}
    meta["split_sources"]=[r for r in _csv(BASE/"share_splits.csv") if r["ticker"] in symbols]
    for reference in ("AAPL","MSFT"):
        ref_path=base/"prices"/(reference+".csv")
        if ref_path.is_file() and reference!=ticker:
            stamp=ref_path.stat()
            prices["reference_days"]=_reference_days(ref_path,stamp.st_mtime_ns,stamp.st_size)
            break
    directory = base/"universe.csv"
    directory = directory if directory.is_file() else BASE/"universe.csv"
    catalog, class_counts = _valuation_roster(directory, directory.stat().st_mtime_ns if directory.is_file() else 0)
    security = catalog.get(ticker, {})
    issuer = security.get("cik")
    meta["valuation_cik"]=issuer
    cover_path=base/"cover_share_counts.csv.gz"
    if cover_path.is_file():
        meta["cover_counts"]=_cover_counts(cover_path,cover_path.stat().st_mtime_ns).get((ticker,issuer),[])
    manual=[r for r in _csv(base/"verified_share_observations.csv") if r["ticker"]==ticker and r["cik"]==issuer]
    local=_csv(base/issuer/(ticker+"-cover.csv")) if issuer else []
    dated={r["date"] for r in meta.get("filings",()) if r.get("form") in ("10-K","10-Q","20-F","40-F") and r.get("date")}
    dated.update(r["filed"] for r in local)
    counts=[]
    for observation in (*manual,*meta.get("cover_counts",()),*local):
        if observation["scope"]=="no_count":continue
        next_publication=min((d for d in dated if d>observation["filed"]),default="")
        if next_publication and (not observation["valid_until"] or next_publication<observation["valid_until"]):
            observation={**observation,"valid_until":next_publication}
        counts.append(observation)
    meta["cover_counts"]=counts
    meta["security_kind"] = security.get("kind","")
    meta["multiple_listed_classes"] = bool(issuer and class_counts[issuer]>1)
    if issuer in CLASS_GROUPS and ticker in CLASS_GROUPS[issuer].values():
        meta["class_map"] = CLASS_GROUPS[issuer]
        meta["class_basis_source"] = CLASS_BASIS[issuer]
        meta["notes"] = [note for note in meta.get("notes",[]) if not note.startswith("주식 종류별 발행수")]
        if issuer == "1652044":
            meta["unlisted_class_proxy"] = "비상장 B주를 정관상 1:1 전환 가능한 A주 종가로 환산한 추정치"
        counts = _csv(BASE/"class_shares.csv") + _csv(base/issuer/"class_shares.csv")
        meta["class_observations"] = [r for r in counts if str(r.get("cik",issuer)).lstrip("0")==issuer]
        prices["companions"] = {symbol:load_prices(symbol,base) for symbol in companion_tickers(ticker,base)}
    units_file=base/"valuation_units.csv"
    verified=next((r for r in _csv(units_file if units_file.is_file() else BASE/"valuation_units.csv")
                   if r["ticker"]==ticker and issuer and "/edgar/data/"+issuer+"/" in r["source"]),None)
    if verified and not meta.get("class_map"):
        meta["valuation_basis"]=verified
        if verified.get("scope")!="per_share":
            meta["notes"]=[n for n in meta.get("notes",[]) if not n.startswith("주식 종류별 발행수")]
        if verified["currency"]=="EUR":
            meta["exchange_source"]=ECB_EURUSD
    if verified and verified["currency"]=="EUR" and prices["history"]:
        fx_path=Path(data_dir)/"eur_usd.csv"
        if not fx_path.exists():
            fx_path=BASE/"eur_usd.csv"
        prices["eur_usd"]={r["date"]:float(r["usd_per_eur"]) for r in _csv(fx_path)}


def parse_class_shares(raw, filing, cik):
    """Use instant DEI cover facts for every known class from one source and measurement date."""
    expected = set(CLASS_GROUPS.get(cik,{}))
    soup = BeautifulSoup(raw,"lxml")
    contexts = {}
    for ctx in soup.find_all("xbrli:context"):
        instant = ctx.find("xbrli:instant")
        dims = ctx.find_all("xbrldi:explicitmember")
        if not instant or len(dims)!=1:
            continue
        member = dims[0].get_text(strip=True).split(":")[-1]
        if re.search("preferred|preference|depositary",member,re.I):
            continue
        match = re.search(r"(?:common)?class([ABC])(?:common|capital|stock|share|member)",member,re.I)
        if match and match.group(1).upper() in expected:
            contexts[ctx.get("id")] = (instant.get_text(strip=True),match.group(1).upper())
    observations = defaultdict(dict)
    for node in soup.find_all("ix:nonfraction"):
        key = contexts.get(node.get("contextref"))
        if not key or node.get("name","").lower()!="dei:entitycommonstocksharesoutstanding":
            continue
        number = _num(node.get_text(strip=True).replace(",",""))
        scale = _num(node.get("scale","0"))
        if number is None or number<0 or scale is None or scale not in range(-9,13):
            continue
        shares = number*(10**int(scale))
        if not shares.is_integer():
            continue
        measured,cls = key
        observations[measured].setdefault(cls,set()).add(int(shares))
    for measured, amounts in sorted(observations.items(),reverse=True):
        if set(amounts)==expected and all(len(v)==1 for v in amounts.values()) and 0<_days(measured,filing["date"])<=120:
            return dict(cik=cik,as_of=measured,filed=filing["date"],source=filing["url"],
                        **{cls: next(iter(values)) for cls,values in amounts.items()})


def _refresh_class_shares(cik,sub,folder):
    if cik not in CLASS_GROUPS:
        return
    path=folder/"class_shares.csv"
    rows=_csv(path)
    existing={r["filed"] for r in rows}
    existing.update(r["filed"] for r in _csv(BASE/"class_shares.csv") if r["cik"]==cik)
    cutoff=(date.today()-timedelta(days=3850)).isoformat()
    for filing in _filings(sub["filings"]["recent"],cik):
        if filing["form"] not in ("10-K","10-Q") or filing["date"]<cutoff or filing["date"] in existing:
            continue
        try:
            observed=parse_class_shares(_get(filing["url"]),filing,cik)
        except (requests.RequestException,ValueError):
            break
        if observed:
            rows.append(observed)
            existing.add(filing["date"])
    if rows:
        _write_csv(path,("cik","as_of","filed","A","B","C","source"),rows)


def _refresh_listing_cover(ticker,cik,folder,filings,online=False):
    from tools.build_cover_shares import FIELDS,cover_blocks,cover_observation
    from lxml.etree import ParserError
    filing=next((f for f in filings if f["form"] in ("10-K","10-Q","20-F","40-F") and f.get("report")),None)
    if not filing:return
    path=folder/(ticker+"-cover.csv")
    saved=_csv(path)
    archive=folder.parent/"cover_share_counts.csv.gz"
    packed=_cover_counts(archive,archive.stat().st_mtime_ns).get((ticker,cik),()) if archive.is_file() else ()
    if any(r["source"]==filing["url"] for r in (*saved,*packed)):return
    cached=folder.parent.parent/".cache"/"filing-research"/"texts"/(filing["accession"]+".json.gz")
    try:
        if cached.is_file():
            blocks=cover_blocks(cached)
        elif online:
            from tools.collect_research_filings import _blocks
            blocks=_blocks(_get(filing["url"]))
        else:
            return
        if not blocks:return
        row=cover_observation(blocks,ticker,filing["form"],filing["report"],filing["date"])
    except (OSError,ValueError,EOFError,ParserError,requests.RequestException):
        return
    row=row or dict(scope="no_count",as_of=filing["report"],shares="",ordinary_per_quote="",rights_source="")
    saved.append(dict(row,ticker=ticker,cik=cik,filed=filing["date"],valid_until="",source=filing["url"]))
    _write_csv(path,FIELDS,saved)


def _refresh_eurusd(data_dir):
    path=Path(data_dir)/"eur_usd.csv"
    existing={r["date"]:r for r in _csv(path)}
    newest=max(existing,default="2014-01-01")
    if _days(newest,date.today().isoformat())<=3:
        return
    raw=_get(f"{ECB_EURUSD}?startPeriod={newest}&format=csvdata").decode("utf-8-sig")
    for r in csv.DictReader(io.StringIO(raw)):
        rate=_num(r.get("OBS_VALUE"))
        if rate and rate>0:
            existing[r["TIME_PERIOD"]]=dict(date=r["TIME_PERIOD"],usd_per_eur=rate)
    if existing:
        _write_csv(path,["date","usd_per_eur"],[existing[k] for k in sorted(existing)])


def _num(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def extract_facts(payload, cik):
    cutoff = (date.today() - timedelta(days=365*12+4)).isoformat()
    output = {}
    namespaces = payload.get("facts", {})
    for metric, aliases in TAGS.items():
        for priority, tag in enumerate(aliases.split()):
            concept = next((ns[tag] for ns in namespaces.values() if tag in ns), {})
            for unit, items in concept.get("units", {}).items():
                if metric not in {"shares","split"} and not re.fullmatch("[A-Z]{3}", unit):
                    continue
                for f in items:
                    if f["end"] < cutoff or f["end"] > f["filed"] or f.get("form", "").split("/")[0] not in {"10-Q","10-K","20-F","40-F","6-K","8-K"}:
                        continue
                    k = (metric, f.get("start",""), f["end"], f["filed"], unit)
                    if k in output and output[k]["priority"] <= priority:
                        continue
                    accession = f["accn"]
                    source = f"{ARCHIVE}/{int(cik)}/{accession.replace('-','')}/{accession}-index.htm"
                    output[k] = dict(metric=metric, start=k[1], end=k[2], filed=k[3], currency=unit,
                                     value=f["val"], priority=priority, source=source)
    from roic_filings import companyfacts_debt
    from book_value import reconciled_facts
    return list(output.values()) + companyfacts_debt(payload, cik) + reconciled_facts(payload, cik, cutoff)


def _days(start, end):
    return (date.fromisoformat(end) - date.fromisoformat(start)).days + 1


class _Facts:
    def __init__(self, rows, cutoff, currency):
        periods = defaultdict(dict)
        self._versions = defaultdict(dict)

        def store(metric, key, record):
            previous = periods[metric].get(key)
            priority = int(record["priority"])
            if metric in {"revenue", "cash_income"}:
                self._versions[metric, key].setdefault((record["filed"], priority), float(record["value"]))
            if previous is not None:
                old_priority = int(previous["priority"])
                if metric in {"cash_income", "income"} and (priority == 0) != (old_priority == 0):
                    # A later parent-only comparative is not a restatement of the EPS numerator.
                    if old_priority == 0:
                        return
                # The EPS footnote can subtract participating securities after the income-statement row.
                elif (record["filed"], -priority, metric=="cash_income" and record["metric"]=="cash_income") <= (
                        previous["filed"], -old_priority, metric=="cash_income" and previous["metric"]=="cash_income"):
                    return
            periods[metric][key] = record

        for r in rows:
            if (r["filed"] > cutoff or r["currency"] not in {currency,"shares","pure"} or
                    (r.get("valid_before") and cutoff>=r["valid_before"])):
                continue
            metric = r["metric"]
            # Older company CSVs combined different XBRL concepts under the same label.
            # Their saved alias priority recovers the original tag without guessing a zero.
            if metric == "debt":
                metric = "debt_noncurrent"
            elif metric == "lt_debt":
                metric = "verified_noncurrent_debt" if int(r["priority"]) == 20 else "debt_noncurrent"
            elif metric == "st_debt":
                priority = int(r["priority"])
                metric = "verified_current_debt" if priority == 20 else "debt_current" if priority == 0 else "short_borrowings"
            key = (r["start"], r["end"])
            store(metric, key, r)
            # Alias 0 on the historical companyfacts export is the explicit basic common
            # numerator. Aliases 1/2 are parent profit and require separate common evidence.
            if metric == "income" and int(r["priority"]) == 0:
                store("cash_income", key, r)
        self.flow = defaultdict(dict)
        self.annual = defaultdict(dict)
        self.durations = defaultdict(dict)
        self.spot = defaultdict(dict)
        self._quarter_evidence = defaultdict(dict)
        self._year_evidence = defaultdict(dict)
        self._bridge_periods = {}
        self._nonadditive = {}
        self.reconciled_debt = set()
        self.statement_debt = set()
        # Some retailers report 12/12/12/16 (or 17) weeks. Only accept the
        # long quarter when reported income-statement periods tie to that year.
        calendar = set().union(*(periods[k] for k in ("revenue","income","operating_income","cash_income","cash_income_parent")))
        self.interim_ends = set()
        self.long_quarters = set()
        for start,end in calendar:
            if not start:
                continue
            span = _days(start,end)
            if 150 <= span <= 210 or 235 <= span <= 305:
                self.interim_ends.add(end)
            if span not in (364,371):
                continue
            q3 = date.fromisoformat(start) + timedelta(weeks=36) - timedelta(days=1)
            q4_start = (q3 + timedelta(days=1)).isoformat()
            if (start,q3.isoformat()) in calendar or (q4_start,end) in calendar:
                self.long_quarters.add((q3.isoformat(),end))
        common_nonadditive = self._nonadditive_starts(periods["cash_income"])
        for metric, records in periods.items():
            if metric not in FLOW:
                self.spot[metric] = {end: float(r["value"]) for (start,end),r in records.items() if not start}
                continue
            by_start = defaultdict(list)
            nonadditive = common_nonadditive if metric == "cash_income" else set()
            if metric in {"revenue", "cash_income"}:
                self._bridge_periods[metric] = records
                self._nonadditive[metric] = nonadditive
            for (start,end),r in sorted(records.items()):
                if not start:
                    continue
                span = _days(start,end)
                value = float(r["value"])
                if metric in {"operating_income","pretax","tax","after_tax_continuing"}:
                    self.durations[metric][start, end] = value
                if 350 <= span <= 380:
                    self.annual[metric][end] = value
                    self._year_evidence[metric][end] = r
                if 65 <= span <= 110 or (span in (112,119) and
                        ((date.fromisoformat(start)-timedelta(days=1)).isoformat(),end) in self.long_quarters):
                    self.flow[metric][end] = (value,r["source"])
                    self._quarter_evidence[metric][end] = (start, (r,))
                elif 150 <= span <= 380 and end not in self.flow[metric] and start not in nonadditive:
                    earlier = [prior for prior in by_start[start] if self._quarter_gap(prior["end"],end)]
                    if metric == "income":
                        basis = self._income_basis(r)
                        earlier = [prior for prior in earlier if self._income_basis(prior) == basis
                                   and not (basis == "common" and start in common_nonadditive)]
                    if len(earlier) == 1:
                        prior = earlier[0]
                        quarter_start = (date.fromisoformat(prior["end"]) + timedelta(days=1)).isoformat()
                        self.flow[metric][end] = (value-float(prior["value"]),r["source"])
                        self._quarter_evidence[metric][end] = (quarter_start, (r, prior))
                by_start[start].append(r)

    def _quarter_gap(self, previous, end):
        return 66 <= _days(previous,end) <= 111 or (previous,end) in self.long_quarters

    @staticmethod
    def _income_basis(record):
        priority = int(record["priority"])
        return "common" if priority == 0 else "parent" if priority in (1,2) else priority

    def _nonadditive_starts(self, records):
        """Two-class allocations can be recalculated for each cumulative period."""
        by_start = defaultdict(list)
        for (start, end), record in records.items():
            if start:
                by_start[start].append(record)
        nonadditive = set()
        for start, same_start in by_start.items():
            ordered = sorted(same_start, key=lambda r: r["end"])
            for earlier, later in zip(ordered, ordered[1:]):
                if not self._quarter_gap(earlier["end"], later["end"]):
                    continue
                quarter_start = (date.fromisoformat(earlier["end"]) + timedelta(days=1)).isoformat()
                quarter = records.get((quarter_start, later["end"]))
                if quarter and not math.isclose(float(earlier["value"]) + float(quarter["value"]),
                                                float(later["value"]), rel_tol=1e-14, abs_tol=1e-6):
                    nonadditive.add(start)
                    break
        return nonadditive

    def _four_quarters(self, metric, end):
        cursor = end
        pieces = []
        for _ in range(4):
            period = self._quarter_evidence[metric].get(cursor)
            if not period:
                return None
            start, records = period
            pieces.append((self.flow[metric][cursor][0], records))
            cursor = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
        if not 364 <= _days(start,end) <= 371:
            return None
        if metric == "income" and len({self._income_basis(r) for _, group in pieces for r in group}) != 1:
            return None
        return start, pieces

    def ttm(self, metric, end):
        result = self._four_quarters(metric, end)
        if result:
            return sum(value for value, _ in result[1])

    def latest_valuation_period(self, day):
        metrics=("revenue","operating_income","income","cash_income")
        # Semiannual filers can publish six or nine months without a separate quarter.
        periods=self.interim_ends.union(*(self.flow[k].keys() | self.annual[k].keys() for k in metrics))
        return max((d for d in periods if d<=day),default="")

    def _annual_ytd_bridge(self, metric, end):
        """Splice only a comparative interim statement and its immediately preceding full year."""
        periods = self._bridge_periods.get(metric, {})
        rejected = self._nonadditive.get(metric, set())
        matches = []
        for (start, stop), current in periods.items():
            if stop != end or not start or start in rejected or not 65 <= _days(start, end) <= 305:
                continue
            year_end = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
            annual = self._year_evidence[metric].get(year_end)
            if (not annual or annual.get("fiscal_year_end") is False or annual["start"] in rejected
                    or not 364 <= _days(annual["start"], year_end) <= 371):
                continue
            # Same filing must give both interim periods. Reject an unreconciled later
            # correction to its comparative unless the full-year balance was also updated.
            for (prior_start, prior_end), prior in periods.items():
                if (prior_start != annual["start"] or current["source"] != prior["source"] or
                        current["filed"] != prior["filed"] or
                        not 364 <= (date.fromisoformat(end) - date.fromisoformat(prior_end)).days <= 371):
                    continue
                priorities = {int(r["priority"]) for r in (annual, current, prior)}
                if metric == "revenue" and len(priorities) != 1:
                    continue
                # Do not bridge common-only EPS allocations unless all three observations
                # were reconciled from additive parent earnings. Explicit common amounts
                # can be recomputed across horizons for participating securities.
                if metric == "cash_income" and priorities != {5}:
                    continue
                versions = self._versions[metric, (prior_start, prior_end)]
                published = [(filed, v) for (filed, p), v in versions.items()
                             if p == int(prior["priority"]) and filed <= annual["filed"]]
                if not published or max(published)[1] != float(prior["value"]):
                    continue
                trailing_start = (date.fromisoformat(prior_end) + timedelta(days=1)).isoformat()
                value = float(annual["value"]) + float(current["value"]) - float(prior["value"])
                matches.append((value, trailing_start, [current, prior, annual]))
        if len(matches) == 1:
            return matches[0]

    def trailing_detail(self, metric, end):
        comparison = {}
        annual = self._year_evidence[metric].get(end)
        if annual and 364 <= _days(annual["start"], end) <= 371:
            value, start, records = float(annual["value"]), annual["start"], [annual]
            method = "reported_annual" if annual.get("fiscal_year_end") is True else "reported_twelve_months"
            if metric == "cash_income":
                four = self._four_quarters(metric, end)
                if four and four[0] == start and all(len(proof) == 1 and int(proof[0]["priority"]) == 0
                                                     for _, proof in four[1]):
                    quarter_sum = sum(amount for amount, _ in four[1])
                    if not math.isclose(value, quarter_sum, rel_tol=1e-14, abs_tol=1e-6):
                        comparison["quarter_sum"] = quarter_sum
                        comparison["quarter_sources"] = list(dict.fromkeys(proof[0]["source"] for _, proof in four[1]))
        else:
            result = self._four_quarters(metric, end)
            if result:
                start, quarters = result
                value = sum(v for v, _ in quarters)
                records = [r for _, group in quarters for r in group]
                method = "four_quarters"
            else:
                bridge = self._annual_ytd_bridge(metric, end)
                if not bridge:
                    return None
                value, start, records = bridge
                method = "annual_ytd_bridge"
        latest = max(records, key=lambda r: (r["filed"], r["end"], r["source"]))
        return dict(value=value, method=method, start=start, end=end, filed=latest["filed"],
                    source=latest["source"], sources=list(dict.fromkeys(r["source"] for r in records)), **comparison)

    def trailing_common_income(self, end):
        detail = self.trailing_detail("cash_income", end)
        return detail["value"] if detail else None

    def debt(self, end):
        def first(*metrics):
            return next((self.spot[k][end] for k in metrics if end in self.spot[k]), None)
        total = first("verified_gross_debt", "gross_debt", "verified_borrowings_ex_leases", "verified_borrowings_immaterial_short")
        if total is not None:
            return total
        combined = first("combined_borrowings")
        if combined is not None:
            self.statement_debt.add(end)
            return combined
        face = first("statement_borrowings", "statement_borrowings_no_current_caption")
        if face is not None:
            self.statement_debt.add(end)
            # Some companies include current maturities in an accrued-liability line.
            # Never add commercial paper to face debt: it may qualify as long term.
            if end in self.spot["statement_borrowings_no_current_caption"]:
                face += first("funded_debt_current", "current_lt") or 0
            return face
        if first("liabilities") == 0:
            return 0.0
        short = first("short_borrowings")
        funded = first("funded_debt_including_maturities")
        if short is not None and funded is not None:
            return short + funded
        current = first("verified_current_debt", "debt_current")
        maturity = first("funded_debt_current", "current_lt")
        if current is None and short is not None and maturity is not None:
            current = short + maturity
        # The reported current-liabilities total can prove no other borrowing is present.
        current_liabilities = first("current_liabilities")
        payables = first("payables_accruals_current")
        if current is None and current_liabilities == 0:
            current = 0.0
        if current is None and current_liabilities is not None:
            # If there is no broad short-term balance, commercial paper may account
            # for the short-term portion, but only when the current-liabilities sum ties.
            short_amount = short if short is not None else first("commercial_paper")
            disclosed = (short_amount or 0) + (maturity or 0)
            payable = first("trade_payables")
            accrued = first("accrued_current")
            other = first("other_current")
            bases = [v for v in (payables, payable) if v is not None]
            if payable is not None:
                bases.extend(payable + v for v in (accrued, other) if v is not None)
            if payables is not None and other is not None:
                bases.append(payables + other)
            if payable is not None and accrued is not None and other is not None:
                bases.append(payable + accrued + other)
            deferred = first("contract_current") or 0
            payroll = first("employee_current") or 0
            taxes = first("tax_payable_current") or 0
            extras = {0, deferred, payroll, taxes, payroll+taxes, deferred+payroll,
                      deferred+taxes, deferred+payroll+taxes}
            if any(current_liabilities-disclosed-base in extras for base in bases):
                current = disclosed
                self.reconciled_debt.add(end)
        noncurrent = first("verified_noncurrent_debt", "debt_noncurrent")
        noncurrent_liabilities = first("noncurrent_liabilities")
        liabilities = first("liabilities")
        if noncurrent_liabilities is None and liabilities is not None and current_liabilities is not None:
            noncurrent_liabilities = liabilities - current_liabilities
        if noncurrent is None and noncurrent_liabilities is not None:
            other = first("other_noncurrent") or 0
            deferred = first("contract_noncurrent") or 0
            tax = first("deferred_tax_noncurrent") or 0
            leases = first("operating_lease_noncurrent") or 0
            if noncurrent_liabilities in (0, other, tax, deferred, leases, other+tax,
                                          other+deferred, other+leases, other+deferred+tax,
                                          other+deferred+leases, other+tax+leases, other+tax+deferred+leases):
                noncurrent = 0.0
                if noncurrent_liabilities != 0:
                    self.reconciled_debt.add(end)
        if noncurrent is not None and current is not None:
            return noncurrent + current

    def capital(self, end):
        equity = self.spot["total_equity"].get(end, self.spot["equity"].get(end))
        cash = self.spot["cash"].get(end)
        debt = self.debt(end)
        if None not in (equity, cash, debt):
            return equity + debt - cash

    def capital_gap(self, end):
        gaps = []
        if end not in self.spot["equity"] and end not in self.spot["total_equity"]:
            gaps.append("자본")
        if end not in self.spot["cash"]:
            gaps.append("현금")
        if self.debt(end) is None:
            if end in self.spot["debt_noncurrent"] or end in self.spot["verified_noncurrent_debt"]:
                gaps.append("유동 차입금 총액")
            else:
                gaps.append("총차입금")
        return "·".join(gaps) + " 미확인"

    def roic(self, end):
        # An annual fiscal figure also covers a full TTM even when a Q4 breakout is absent.
        def trailing(metric):
            annual = self.annual[metric].get(end)
            if annual is not None:
                return annual
            quarters = self.ttm(metric, end)
            if quarters is not None:
                return quarters
            periods = self.durations[metric]
            # Interim reports may disclose only the six- or nine-month cumulative
            # amounts. Prior FY + current YTD - comparative YTD spans exactly one FY.
            for (start, stop), current in periods.items():
                if stop != end or not 65 <= _days(start, stop) <= 305:
                    continue
                last_fy = (date.fromisoformat(start)-timedelta(days=1)).isoformat()
                if last_fy not in self.annual[metric]:
                    continue
                prior_start = next((s for s, e in periods if e==last_fy and 350<=_days(s,e)<=380), None)
                if prior_start:
                    match = [(e, v) for (s,e),v in periods.items() if s==prior_start and 358<=_days(e,end)<=374]
                    if len(match)==1:
                        return self.annual[metric][last_fy] + current - match[0][1]
        operating, tax, pretax = (trailing(k) for k in ("operating_income", "tax", "pretax"))
        if pretax is None and tax is not None:
            after_tax = trailing("after_tax_continuing")
            if after_tax is not None:
                pretax = after_tax + tax
        missing = [label for value, label in ((operating, "영업이익"), (tax, "법인세"), (pretax, "세전이익"))
                   if value is None]
        if missing:
            return None, "최근 12개월 " + "·".join(missing) + " 공시 부족"
        if pretax == 0:
            return None, "최근 12개월 세전이익 0으로 실효세율 산출 불가"
        capital = self.capital(end)
        if capital is None:
            return None, "기말 " + self.capital_gap(end)
        # Use a matching prior fiscal quarter, including 52/53-week accounting calendars.
        dates = self.spot["equity"].keys() | self.spot["total_equity"].keys()
        prior = [day for day in dates if 350 <= _days(day, end) <= 380]
        if not prior:
            return None, "전년 동분기 투자자본 공시 부족"
        quarter_dates = self.flow["operating_income"].keys() | self.flow["revenue"].keys() | self.flow["income"].keys()
        previous_day = min(prior, key=lambda day: (day not in quarter_dates, abs(_days(day, end)-366)))
        previous = self.capital(previous_day)
        if previous is None:
            return None, "전년 동분기 " + self.capital_gap(previous_day)
        if capital + previous <= 0:
            return None, "평균 투자자본이 0 이하"
        rate = tax / pretax
        notes = []
        if any(day in self.spot["verified_borrowings_immaterial_short"] and day not in self.spot["verified_gross_debt"]
               for day in (end, previous_day)):
            notes.append("공시상 비중요한 미공개 단기차입 제외 · 별도 금융리스 차이 가능")
        if end in self.statement_debt or previous_day in self.statement_debt:
            notes.append("공시 표시 차입금 기준 · 기타부채에 포함된 차입금·금융리스 차이 가능")
        if end in self.reconciled_debt or previous_day in self.reconciled_debt:
            notes.append("재무상태표 차입금 대사 기준 · 별도 금융리스 차이 가능")
        if any(day in self.spot["verified_borrowings_ex_leases"] and day not in self.spot["verified_gross_debt"]
               for day in (end, previous_day)):
            notes.append("공시 차입금 기준 · 별도 금융리스 잔액 미확인")
        if pretax < 0:
            notes.append("세전손실")
        if tax < 0:
            notes.append("법인세 혜택")
        if rate < 0 or rate > 1:
            notes.append(f"실효세율 {rate:.1%}")
        return 200 * operating * (1-rate) / (capital + previous), " · ".join(notes)


def _rebase_shares(shares, measured, events):
    factor = math.prod(value for day,value in events.items() if day>measured)
    return shares*factor


def last_valuation_day(prices):
    from report_routes import completed_session
    through=prices.get("sessions",{}).get("through") or completed_session().isoformat()
    excluded=set(prices.get("sessions",{}).get("excluded",()))
    return max((r["date"] for r in prices.get("history",()) if r["date"]<=through and r["date"] not in excluded
                and r["date"]!=prices.get("partial_session") and (_num(r.get("close")) or 0)>0),default="")


class _QuarterValuation:
    def __init__(self, rows, prices, metadata, currency):
        from book_value import BookValues
        self.book_values = BookValues(rows, currency)
        self.rows, self.meta, self.currency = rows, metadata, currency
        self.primary = metadata.get("valuation_ticker","")
        self.prices = {}
        self.splits = {}
        self.uncertain_splits = {}
        self.unverified_price_bases = set()
        for symbol, series in {self.primary:prices, **prices.get("companions",{})}.items():
            if series.get("price_basis_verified") is False:
                self.unverified_price_bases.add(symbol)
            self.prices[symbol] = {r["date"]:float(r["close"]) for r in series.get("history",[])
                                   if r["date"]!=series.get("partial_session") and (_num(r.get("close")) or 0)>0}
            # Yahoo Close is already adjusted for splits. Convert the original *shares* to its basis.
            start = series.get("split_data_from")
            events={r["effective"]:float(r["ratio"]) for r in metadata.get("split_sources",[]) if r["ticker"]==symbol}
            events.update(series.get("splits",{}))
            self.splits[symbol] = {d:float(v) for d,v in events.items() if _num(v) and float(v)>0}
            uncertain=set()
            for r in rows:
                if r["metric"]!="split" or (start and r["end"]>=start):
                    continue
                # XBRL may tag announcement, record and execution for the same split.
                # A ratio disclosure alone does not establish an ex-date.
                if not any(_num(r["value"])==ratio and abs(_days(d,r["end"]))<=210 for d,ratio in self.splits[symbol].items()):
                    uncertain.add(r["end"])
            self.uncertain_splits[symbol]=uncertain
        self.days = sorted(self.prices[self.primary])
        self.reference = prices.get("reference_days",[])
        self.fx = prices.get("eur_usd",{})
        self.fx_days = sorted(self.fx)
        from exchange_rates import table,ars_table
        self.fx_directory=prices.get("_fx_directory")
        self.ecb=table(prices["_fx_directory"]) if prices.get("_fx_directory") and currency!="USD" else ([],{})
        self.ars=ars_table(prices["_fx_directory"]) if prices.get("_fx_directory") and currency=="ARS" else ([],{})
        self.shares = [r for r in rows if r["metric"] in {"shares","shares_rounded_100k"} and not r.get("start") and
                       r["currency"]=="shares" and _num(r.get("value")) and float(r["value"])>0]

    def published_cap(self, day, quoted):
        """Verify a contemporary publisher aggregate against the full class in a recent SEC cover."""
        if (not self.days or day!=self.days[-1] or not 0<=_days(day,date.today().isoformat())<=7 or
                self.primary in self.unverified_price_bases or self.meta.get("multiple_listed_classes") or
                self.meta.get("class_map") or quoted.get("ticker")!=self.primary or quoted.get("date")!=day or
                quoted.get("currency")!="USD" or quoted.get("source")!="https://finance.yahoo.com/quote/"+self.primary+"/"):
            return None
        cap=_num(quoted.get("value"))
        price=_num(quoted.get("price"))
        close=self.prices[self.primary][day]
        if not cap or cap<=0 or not price or price<=0 or abs(price-close)>.0051:return None
        if "checked_epoch" in quoted:
            checked_at=_num(quoted["checked_epoch"])
            session_start=datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()
            if checked_at is None or not session_start<=checked_at<=time.time():return None
        checked=[r for r in self.meta.get("cover_counts",()) if r["filed"]<day and
                 (not r["valid_until"] or day<=r["valid_until"]) and 0<=_days(r["as_of"],day)<=400]
        cover=max(checked,key=lambda r:(r["filed"],r["as_of"]),default=None)
        if not cover or cover["scope"] not in ("single","ads","renamed","interim_ads","dividend_record_ads","completed_issuance"):return None
        split_basis=cover.get("split_adjusted_through") or cover["as_of"]
        if any(d>=split_basis for d in self.uncertain_splits[self.primary]):return None
        shares=_rebase_shares(float(cover["shares"]),split_basis,self.splits[self.primary])
        expected=shares*close/float(cover["ordinary_per_quote"])
        # Legacy records omit displayed precision. Only accept an exact dollar match for those.
        rounding=_num(quoted.get("rounding_step")) or 0
        if abs(cap-expected)>max(.5,rounding/2):return None
        return dict(value=cap,source=quoted["source"],basis="Yahoo 게시 시가총액 · 동일 종가·SEC 전체 보통주 수 대조",
                    shares_date=cover["as_of"],shares_source=cover["source"])

    def _cap(self, day, row, *, filing_cutoff=None):
        m = self.meta
        cutoff = filing_cutoff or (date.fromisoformat(day)-timedelta(days=1)).isoformat()
        classes = m.get("class_map")
        for symbol in set(classes.values()) if classes else (self.primary,):
            if symbol in self.unverified_price_bases and any(d>day for d in self.splits[symbol]):
                return None,f"{symbol} CSV 종가의 이후 주식분할 반영 여부 미확인"
        if classes:
            snapshots = [r for r in m.get("class_observations",[]) if r["filed"]<=cutoff and
                         1 <= _days(r["as_of"],day)<=230]
            if not snapshots:
                return None,"해당 시점 공개된 클래스별 주식수 없음"
            observed = max(snapshots,key=lambda r:(r["as_of"],r["filed"]))
            cap = 0
            for cls,symbol in classes.items():
                count = _num(observed.get(cls))
                price = self.prices.get(symbol,{}).get(day)
                if count is None or count<0:
                    return None, f"{cls}주 발행수 미확인"
                if price is None:
                    return None, f"{symbol} 동일 거래일 종가 없음"
                if any(d>=observed["as_of"] for d in self.uncertain_splits.get(symbol,())):
                    return None,f"{symbol} 분할 효력일 미확인"
                cap += _rebase_shares(count,observed["as_of"],self.splits[symbol]) * price
            row.update(shares_date=observed["as_of"], shares_source=observed.get("source",""))
            method=m.get("unlisted_class_proxy") or "클래스별 종가와 발행수 합산"
            if row.get("fundamentals_filed","")>observed["filed"]:
                method+=f" · 최신 검증 주식수 {observed['as_of']}"
            return cap,method
        # These covers match the traded security, its dated count and, where needed, depositary or conversion rights.
        # A later periodic filing supersedes the earlier cover even when its share count could not be verified.
        eligible=[r for r in m.get("cover_counts",()) if r["filed"]<=cutoff and
                  (not r["valid_until"] or day<=r["valid_until"]) and 1<=_days(r["as_of"],day)<=230]
        cover=max(eligible,key=lambda r:(r["filed"],r["as_of"]),default=None)
        if cover and m.get("multiple_listed_classes"):
            return None,"복수 상장 종목의 클래스별 종가와 발행수 대조 필요"
        if cover and cover["scope"]=="unresolved_classes":
            return None,"공시 표지의 복수 보통주 종류 · 전체 클래스 발행수와 가격·전환권 미확인"
        retired=cover if cover and cover["scope"]=="retired_b" else None
        if retired:
            row["class_basis_source"]=retired["rights_source"]
            cover=None
        if cover and cover["scope"] not in {"converted_ab","class_proxy_ads"} and any(
                r["end"]==cover["as_of"] and r["filed"]==cover["filed"] and int(r["priority"])==0
                and float(r["value"])!=float(cover["shares"]) for r in self.shares):
            cover=None
        if cover and not any(cover["as_of"]<r["end"]<=day and r["filed"]<=cutoff and int(r["priority"])==0 for r in self.shares):
            measured=cover["as_of"]
            split_basis=cover.get("split_adjusted_through") or measured
            if any(d>=split_basis for d in self.uncertain_splits[self.primary]):
                return None,"분할 효력일·조정 주식수 미확인"
            count=_rebase_shares(float(cover["shares"]),split_basis,self.splits[self.primary])
            units=float(cover["ordinary_per_quote"])
            row.update(shares_date=measured,shares_source=cover["source"],ordinary_shares_per_quote=units,
                       share_unit_source=cover.get("rights_source") or cover["source"])
            if cover.get("rights_source"):
                row["class_basis_source"]=cover["rights_source"]
            note={"single":"SEC 표지의 해당 보통주 발행수",
                  "completed_issuance":"SEC 공시에서 확인한 증자 완료 후 보통주 수",
                  "ads":f"SEC 표지의 전체 보통주 발행수 · ADS당 기초주식 {units:g}주",
                  "class_proxy_ads":f"비상장 A주를 상장 B주 가격으로 평가한 추정 시가총액 · ADR당 B주 {units:g}주 · 자기주식 제외",
                  "renamed":"SEC 보통주 발행수 · 현재 티커로 명칭 변경 및 동일 CUSIP 확인",
                  "interim_ads":f"SEC 중간 공시의 자기주식 제외 전체 보통주 수 · ADS당 기초주식 {units:g}주",
                  "dividend_record_ads":f"SEC 배당 기준일 전체 보통주 수 · 지급 총액을 주당 배당으로 나눔 · ADS당 기초주식 {units:g}주",
                  "non_economic_b":"SEC 공시의 배당·경제권 보통주 발행수 · 경제권 없는 B종 지배권주 제외",
                  "converted_ab":"비상장 B주를 공시상 1:1 전환 가능한 A주 종가로 환산한 추정치"}[cover["scope"]]
            return count*row["quarter_close"]/units,note
        basis = m.get("valuation_basis") or {}
        units = None
        if basis:
            if day < basis["valid_from"]:
                return None,"해당 시점 예탁·주식 비율 미확인"
            if basis.get("scope")=="per_share":
                return None,"예탁비율 확인 · 전체 보통주 수와 클래스별 가격 기준 미확인"
            units = _num(basis.get("ordinary_shares_per_quote"))
        elif m.get("security_kind")=="ADR":
            return None,"ADR 1주당 기초주식 수 미확인"
        elif m.get("multiple_listed_classes") or not (m.get("ordinary_single_class") or retired):
            return None,"주식 종류별 발행수·가격 기준 미확인"
        else:
            units = 1.0
        if not units or units<=0:
            return None,"예탁·주식 비율 미확인"
        observed = [r for r in self.shares if r["filed"]<=cutoff and 1 <= _days(r["end"],day)<=230 and
                    (not r.get("valid_before") or day<=r["valid_before"])]
        # An undimensioned cover count is additional evidence for one quoted class.
        # Consolidated balance-sheet totals alone cannot establish a single share class.
        if not basis:
            observed = [r for r in observed if int(r["priority"])==0]
        if not observed:
            return None,"해당 시점 확인된 보통주 발행수 없음"
        measured = max(r["end"] for r in observed)
        original = min((r for r in observed if r["end"]==measured),key=lambda r:(int(r["priority"]),r["filed"]))
        events = self.splits[self.primary]
        if any(d>=measured for d in self.uncertain_splits[self.primary]):
            return None,"분할 효력일·조정 주식수 미확인"
        if int(original["priority"])>0 and any(measured < d <= original["filed"] for d in events):
            return None,"공시 주식수의 분할 반영 시점 불명"
        count = _rebase_shares(float(original["value"]),measured,events)
        row.update(shares_date=measured,shares_source=original.get("source",""))
        description = basis.get("description") or ("Class B 전량 전환 후 공시된 Class A 보통주 발행수" if retired else "공시 보통주 발행수 기준")
        if original["metric"]=="shares_rounded_100k":
            description += " · 유통주식 수 10만 주 단위 공시"
        return count*row["quarter_close"]/units, description

    def calculate(self,end,*,filing_cutoff=None):
        row = dict(quarter_close=None, price_date="",market_cap=None,currency=self.currency,fundamentals_date="",fundamentals_source="",fundamentals_filed="",valuation_status="",
                   pbr_fundamentals_date="",pbr_fundamentals_filed="",pbr_fundamentals_source="",
                   per=None,pbr=None,psr=None,per_status="",pbr_status="",psr_status="")
        idx = bisect.bisect_right(self.days,end)-1
        if idx<0:
            reason = ("저장된 주가 이력 시작 전 · "+self.days[0]) if self.days else "분기 말 거래일 종가 없음"
        elif _days(self.days[idx],end)>8:
            reason = "분기 말 종가 없음 · 마지막 관측 "+self.days[idx]
        else:
            day = self.days[idx]
            reference_idx = bisect.bisect_right(self.reference,end)-1
            expected = self.reference[reference_idx] if reference_idx>=0 else ""
            if expected>day and not filing_cutoff:
                reason = f"분기 말 거래일({expected}) 종가 누락 · 마지막 관측 {day}"
                return dict(row,price_date=day,valuation_status=reason,per_status=reason,pbr_status=reason,psr_status=reason)
            deadline = date.fromisoformat(end)
            weekday_end = (deadline-timedelta(days=max(0,deadline.weekday()-4))).isoformat()
            unverified = not (day==weekday_end or day==end or (day==expected and self.reference[-1]>end))
            row.update(price_date=day,quarter_close=self.prices[self.primary][day])
            # Companyfacts records filing dates, not acceptance times. Exclude filings on the price date.
            cutoff = filing_cutoff or (date.fromisoformat(day)-timedelta(days=1)).isoformat()
            known = _Facts(self.rows,cutoff,self.currency)
            metrics=("revenue","operating_income","income","cash_income")
            last = known.latest_valuation_period(cutoff)
            row["fundamentals_date"] = last
            if last:
                urls = {known.flow[k][last][1] for k in metrics if last in known.flow[k]}
                if not urls:
                    urls={r["source"] for records in known._bridge_periods.values() for (s,e),r in records.items()
                          if e==last and s and (150<=_days(s,e)<=210 or 235<=_days(s,e)<=305)}
                filings = [(r["filed"],r["source"]) for r in self.rows if r["end"]==last and
                           r["metric"] in metrics and r["currency"]==self.currency and r["filed"]<=cutoff and
                           (r["source"] in urls or (r["start"] and 350<=_days(r["start"],last)<=380 and
                              _num(r["value"])==known.annual[r["metric"]].get(last)))]
                if filings:
                    row["fundamentals_filed"],row["fundamentals_source"] = max(filings)
            cap,method = self._cap(day,row,filing_cutoff=filing_cutoff)
            row.update(market_cap=cap,valuation_status=method + (f" · {day} 최종 관측, 거래일 미검증" if unverified else ""))
            reason = "" if cap else method
            fx = 1 if self.currency=="USD" else None
            if self.currency!="USD":
                from exchange_rates import rate_on,yahoo_rate
                observation=rate_on(self.ecb,self.ars,day,self.currency,"USD")
                if not observation and filing_cutoff and self.fx_directory:
                    observation=yahoo_rate(self.fx_directory,day,self.currency)
                if observation:
                    fx=observation["rate"]
                    row.update(fx_date=observation["date"],fx_rate=fx,fx_source=observation["source"])
            if self.currency=="EUR" and fx is None:
                k = bisect.bisect_right(self.fx_days,day)-1
                if k>=0 and _days(self.fx_days[k],day)<=7:
                    fx = _num(self.fx[self.fx_days[k]])
                    row.update(fx_date=self.fx_days[k],fx_rate=fx,fx_source=ECB_EURUSD)
            if not reason and (not fx or fx<=0):
                reason = self.currency+"→USD 환율 없음"
            recent=bool(last and _days(last,cutoff)<=(400 if filing_cutoff else 230))
            if not recent:
                reason = reason or "해당 시점 공개된 최근 분기 재무 없음"
            if recent:
                equity, row["pbr_fundamentals_date"], row["pbr_fundamentals_filed"], row["pbr_fundamentals_source"], row["pbr_status"] = self.book_values.at(day,last,filing_cutoff=filing_cutoff)
                def trailing(key,metric):
                    detail=known.trailing_detail(metric,last)
                    if detail:
                        row[key+"_method"]=detail["method"]
                        row[key+"_start"]=detail["start"]
                        row[key+"_fundamentals_date"]=detail["end"]
                        row[key+"_fundamentals_filed"]=detail["filed"]
                        row[key+"_fundamentals_source"]=detail["source"]
                        row[key+"_sources"]=detail["sources"]
                        if key=="per" and "quarter_sum" in detail:
                            total=detail["quarter_sum"]
                            row.update(per_quarter_sum=total,per_quarter_sources=detail["quarter_sources"],
                                       per_quarter_sum_multiple=cap/(total*fx) if not reason and total>0 else None)
                        return detail["value"]
                amounts = (("per",trailing("per","cash_income"),"최근 4분기 보통주 귀속 순이익 미확인","적자","순이익 0"),
                           ("pbr",equity,"보통주 자본 없음","자본잠식","자본 0"),
                           ("psr",trailing("psr","revenue"),"최근 4분기 매출 없음","음수 매출","매출 0"))
                for key,val,missing,negative,zero in amounts:
                    row[key+"_denominator"]=val
                    if val is not None and val>0 and not reason:
                        row[key] = cap/(val*fx)
                    elif val is not None and val<=0:
                        row[key+"_status"] = negative if val<0 else zero
                    else:
                        row[key+"_status"] = reason or missing
        if reason:
            row["valuation_status"] = row["valuation_status"] or reason
            for key in ("per_status","pbr_status","psr_status"):
                row[key] = row[key] or reason
        return row


def _reporting_currency(rows,as_of):
    # A legacy revenue tag can disappear when the issuer changes reporting currency.
    # Choose from the latest disclosed operating period before consulting metric or history.
    metrics=("revenue","operating_income","income","cash_income")
    duration=[r for r in rows if r["metric"] in metrics and r["start"] and r["end"]<=as_of and
              r["filed"]<=as_of and 65<=_days(r["start"],r["end"])<=380]
    if not duration:
        return None
    latest_end=max(r["end"] for r in duration)
    latest=[r for r in duration if r["end"]==latest_end]
    metric=next(k for k in metrics if any(r["metric"]==k for r in latest))
    currencies={r["currency"] for r in latest if r["metric"]==metric}
    if len(currencies) == 1:
        return currencies.pop()
    # Foreign issuers often also translate their annual statement into USD.
    def coverage(unit):
        facts = _Facts(rows,as_of,unit)
        ends = facts.flow["revenue"].keys() | facts.flow["operating_income"].keys() | facts.flow["income"].keys()
        return len(ends), sum(r["currency"]==unit and r["metric"]==metric for r in duration), unit
    return max(currencies,key=coverage)


def valuation_on(rows,prices,metadata,day,*,filing_cutoff=None):
    if not day:
        return {}
    cutoff=filing_cutoff or (date.fromisoformat(day)-timedelta(days=1)).isoformat()
    known=[r for r in rows if r["filed"]<=cutoff and r["end"]<=cutoff]
    currency=_reporting_currency(known,cutoff)
    # Prices and common market capitalization are in USD even before the first income statement.
    result=_QuarterValuation(rows,prices,metadata,currency or "USD").calculate(day,filing_cutoff=filing_cutoff)
    if not currency:
        result["currency"]=""
    return result if result["price_date"]==day else {}


def latest_valuation(rows, prices, metadata, cik, data_dir, *, cutoff=None):
    from financial_snapshot import latest_periodic_filing
    cutoff = cutoff or datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    day = last_valuation_day(prices)
    result = valuation_on(rows, prices, metadata, day, filing_cutoff=cutoff)
    latest = latest_periodic_filing(data_dir, cik, cutoff)
    result["filing_cutoff"]=cutoff
    if day:
        from report_routes import completed_session
        result["expected_price_date"]=prices.get("sessions",{}).get("through") or completed_session().isoformat()
        result["price_source"]=next((r.get("source") for r in reversed(prices["history"]) if r["date"]==day),None) or prices.get("source","")
    if day and latest:
        if latest["period"] > result.get("fundamentals_date",""):
            result.update(fundamentals_date=latest["period"], fundamentals_filed=latest["filed"],
                          fundamentals_source=latest["url"])
        for key in ("per", "pbr", "psr"):
            basis=result.get(key+"_fundamentals_date") or result.get("fundamentals_date","")
            missing_period=basis < latest["period"]
            latest_missing=(not result.get(key+"_fundamentals_date") and not result.get(key+"_status") in
                            {"적자","자본잠식","순이익 0","자본 0","음수 매출","매출 0"}
                            and result.get("fundamentals_source")==latest["url"])
            if missing_period or latest_missing:
                result[key] = None
                result[key+"_status"] = "최신 실적 공시 · 분모 원표 확인 중"
                for suffix in ("_denominator", "_start", "_method", "_sources", "_fundamentals_date",
                               "_fundamentals_filed", "_fundamentals_source"):
                    result.pop(key+suffix, None)
                if key=="per":
                    for field in ("per_quarter_sum", "per_quarter_sources", "per_quarter_sum_multiple"):
                        result.pop(field, None)
    if day and any(result.get(key) is None and result.get(key+"_status") not in {"적자","순이익 0","음수 매출","매출 0","자본잠식","자본 0"} for key in ("per","psr","pbr")):
        from valuation_sources import apply
        from tools.collect_yahoo_valuation import read
        apply(read(data_dir,metadata.get("valuation_ticker","")),result,prices,latest,metadata,data_dir,cutoff)
    return result


def financial_rows(rows, prices, metadata):
    today=date.today()
    cutoff = (today-timedelta(days=3652)).isoformat()
    currency=_reporting_currency(rows,today.isoformat())
    if not currency:
        return []
    all_facts = _Facts(rows,today.isoformat(),currency)
    quarters=sorted(set(all_facts.flow["revenue"]) | set(all_facts.flow["operating_income"]) | set(all_facts.flow["income"]))
    valuation = _QuarterValuation(rows,prices,metadata,currency)
    output = []
    for i,end in enumerate(quarters):
        if end < cutoff:
            continue
        revenue,source = all_facts.flow["revenue"].get(end,(None,None))
        op,op_source = all_facts.flow["operating_income"].get(end,(None,None))
        source=source or op_source or all_facts.flow["income"][end][1]
        row = dict(date=end, revenue=revenue, operating_income=op,
                   operating_margin=100*op/revenue if revenue and op is not None else None,
                   currency=currency,source=source,per=None,pbr=None,psr=None,roic=None,per_status="")
        row["roic"], row["roic_status"] = all_facts.roic(end)
        row.update(valuation.calculate(end))
        output.append(row)
    return output


def _numbers(rows,fields):
    return [dict(r,**{k:_num(r.get(k)) for k in fields}) for r in rows]


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _write_json(path,value):
    _atomic(path,json.dumps(value,ensure_ascii=False,allow_nan=False).encode("utf-8"))


_price_lock = threading.RLock()
_yahoo_request_lock = threading.Lock()
_last_yahoo_request = 0.0


def yahoo_enabled():
    return os.environ.get("YAHOO_AUTHORIZED","1").strip().lower() not in {"0","no","false","off"}


def _price_metadata(dest):
    # Recover the matching split basis after interruption between the two atomic replacements.
    pending=dest.with_suffix(".pending")
    if pending.exists():
        staged=_read_json(pending)
        if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest()==staged["sha256"]:
            _write_json(dest.with_suffix(".json"),staged["metadata"])
        pending.unlink(missing_ok=True)
    return _read_json(dest.with_suffix(".json"))


def daily_turnover(close, volume):
    close,volume=_num(close),_num(volume)
    if close is not None and close>0 and volume is not None and volume>=0:
        return close*volume
    return None


def load_prices(ticker,data_dir):
    symbol = _ticker(ticker)
    change = listing_changes(data_dir).get(symbol,{})
    trading_from = change.get("effective","")
    halt_periods=listing_records(data_dir,"listing_halts.csv").get(symbol,())
    halt=next((r for r in reversed(halt_periods) if r["active"]=="1"),None)
    if halt and halt.get("resume_date") and halt.get("resume_time"):
        now_et=datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M:%S")
        if now_et>=halt["resume_date"]+" "+halt["resume_time"]:
            halt=None
    folder = Path(data_dir)/"prices"
    with _price_lock:
        dest=folder/f"{symbol}.csv"
        meta = _price_metadata(dest)
        history = _numbers(_csv(dest),("close","adj_close","volume"))
    listing_file=Path(data_dir)/"listing_closes"/f"{symbol}.csv"
    if history and listing_file.is_file() and listing_file.stat().st_mtime_ns>dest.stat().st_mtime_ns:
        supplemental=_numbers(_csv(listing_file),("close","adj_close","volume"))
        observed={r["date"]:r["close"] for r in history if r["date"]!=meta.get("partial_session")}
        overlap=[(observed[r["date"]],r["close"]) for r in supplemental if r["date"] in observed]
        last=max(observed,default="")
        if len(overlap)>=3 and all(a and b and abs(a-b)<.005 for a,b in overlap[-10:]):
            added=[r for r in supplemental if r["date"]>last and r["close"]]
            if added:
                history=[r for r in history if r["date"]<=last]+added
                meta["partial_session"]=""
    if trading_from:
        history = [r for r in history if r["date"]>=trading_from]
    if not history:
        history = _numbers(_csv(listing_file),("close","adj_close","volume"))
        if trading_from:
            history = [r for r in history if r["date"]>=trading_from]
        if history:
            meta = {"status":"Yahoo 일별 종가", "price_basis_verified":False}
    verified = _numbers(listing_records(data_dir,"verified_listing_closes.csv").get(symbol,()),("close","volume"))
    if verified:
        by_date = {r["date"]:r for r in history}
        split_day = max(meta.get("splits",{}),default="")
        for bar in verified:
            day,close = bar["date"],bar["close"]
            if day<max(trading_from,split_day) or not close or close<=0 or not bar["volume"] or bar["volume"]<=0:
                continue
            previous = by_date.get(day,{})
            adjustment = (previous.get("adj_close") or previous.get("close") or close) / (previous.get("close") or close)
            by_date[day] = dict(date=day,close=close,adj_close=close*adjustment,volume=bar["volume"],source=bar["source"])
            if day==meta.get("partial_session"):
                meta["partial_session"]=""
        history = sorted(by_date.values(),key=lambda r:r["date"])
    source = f"https://finance.yahoo.com/quote/{symbol}/history/"
    halt_reference=None
    halt_trade=None
    if halt:
        sources=listing_records(data_dir,"listing_halt_last_trades.csv").get(symbol,())
        halt_trade=next((r for r in reversed(sources) if r["halt_date"]==halt["halt_date"] and (_num(r["price"]) or 0)>0),None)
        if history and halt.get("first_halted_session") and history[-1]["date"]>=halt["first_halted_session"]:
            halt_reference=dict(price=history[-1]["close"],date=history[-1]["date"],source=source)
    blocked=[]
    for period in halt_periods:
        start=period.get("first_halted_session")
        end=period.get("first_resumed_session") or (period.get("last_seen","")[:10] if period["active"]!="1" else "")
        if start and (end or period["active"]=="1"):
            blocked.append((start,end))
    def halted_day(day):
        return any(start<=day and (not end or day<end) for start,end in blocked)
    if blocked:
        history=[r for r in history if not halted_day(r["date"])]
    quote = None
    if history:
        last = history[-1]
        prev = history[-2]["close"] if len(history)>1 else None
        quote = dict(price=last["close"],date=last["date"],currency="USD",source=last.get("source") or source,
                     change=last["close"]-prev if prev else None,
                     change_pct=100*(last["close"]/prev-1) if prev else None)
    live = meta.get("quote")
    if live and history and history[-1].get("source") and live["date"][:10]<=history[-1]["date"]:
        live=None
    if live and live["date"]>=trading_from and not halted_day(live["date"][:10]) and ((quote and live["date"]>=quote["date"]) or (trading_from and not quote)):
        quote = dict(live,source=source)
    listings = Path(data_dir)/"listing_quotes.csv"
    snapshot = _listing_quotes(listings,listings.stat().st_mtime_ns).get(symbol) if not quote and listings.is_file() else None
    if snapshot and snapshot["observed_at"][:10]<trading_from:
        snapshot=None
    former_quote=None
    if trading_from and not quote and not snapshot:
        former=change["former_ticker"]
        prior=next((r for r in reversed(_csv(folder/(_ticker(former)+".csv"))) if r["date"]<trading_from and (_num(r["close"]) or 0)>0),None)
        if prior:
            former_quote=dict(ticker=former,date=prior["date"],price=float(prior["close"]),source=f"https://finance.yahoo.com/quote/{former}/history/")
    for row in history:
        row["turnover"]=daily_turnover(row.get("close"),row.get("volume")) if row["date"]!=meta.get("partial_session") else None
    return dict(history=history,quote=quote,listing_quote=snapshot,former_quote=former_quote,trading_from=trading_from,
                trading_halt=halt,halt_reference=halt_reference,halt_trade=halt_trade,source=source,partial_session=meta.get("partial_session",""),
                splits=meta.get("splits",{}),split_data_from=meta.get("split_data_from"),
                dividends=meta.get("dividends",[]),dividend_from=meta.get("dividend_from"),dividend_through=meta.get("dividend_through"),
                dividend_query_version=meta.get("dividend_query_version"),price_basis_verified=meta.get("price_basis_verified",meta.get("status")!="Yahoo CSV"),
                status=meta.get("status","Yahoo 시세 조회 대기" if not history else "저장된 시세"))


def _store_prices(ticker,rows,meta,data_dir,full=False):
    with _price_lock:
        folder = Path(data_dir)/"prices"
        dest = folder/f"{_ticker(ticker)}.csv"
        merged = {r["date"]:r for r in _csv(dest)}
        old_meta = _price_metadata(dest)
        if full:
            if merged and max(merged)>rows[-1]["date"]:
                raise ValueError("Yahoo 응답이 저장된 시세보다 오래되었습니다.")
            merged = {}
        elif merged and meta.get("status")=="Yahoo CSV":
            incoming_dates={r["date"] for r in rows}
            overlap=[r for r in rows if r["date"] in merged]
            meta["price_basis_verified"]=bool(old_meta.get("split_data_from") and overlap and
                all(math.isclose(float(merged[r["date"]]["close"]),r["close"],rel_tol=.0001) for r in overlap)
                and max(incoming_dates)<=max(merged))
            if set(merged)-incoming_dates and any(
                not 0.8<=float(merged[r["date"]]["close"])/r["close"]<=1.25
                for r in rows if r["date"] in merged
            ):
                raise ValueError("겹치는 거래일의 가격 조정 기준이 다릅니다. 기존 기간 전체를 포함한 Yahoo CSV를 가져오세요.")
        merged.update({r["date"]:r for r in rows})
        if not full and meta.get("status")!="Yahoo CSV":
            # Replace the queried event window so corrections and cancellations are applied.
            event_start=meta.get("dividend_from")
            if event_start:
                meta["dividends"]=[e for e in old_meta.get("dividends",[]) if e["date"]<event_start]+meta.get("dividends",[])
                meta["dividend_from"]=min(old_meta.get("dividend_from") or event_start,event_start)
            meta={**old_meta,**meta,"splits":{**old_meta.get("splits",{}),**meta.get("splits",{})}}
        if meta.get("status")=="Yahoo CSV" and old_meta.get("splits"):
            meta["splits"]=old_meta["splits"]
        if meta.get("status")=="Yahoo CSV" and meta.get("price_basis_verified"):
            for k in ("dividends","dividend_from","dividend_through","splits","split_data_from"):
                if k in old_meta:
                    meta[k]=old_meta[k]
        content=_csv_bytes(PRICE_FIELDS,(merged[d] for d in sorted(merged)))
        pending=dest.with_suffix(".pending")
        _write_json(pending,{"sha256":hashlib.sha256(content).hexdigest(),"metadata":meta})
        _atomic(dest,content)
        _write_json(dest.with_suffix(".json"),meta)
        pending.unlink(missing_ok=True)
        return load_prices(ticker,data_dir)


def import_prices(ticker,content,data_dir):
    _ticker(ticker)
    if len(content)>8_000_000:
        raise ValueError("8MB 이하 Yahoo 가격 CSV를 선택하세요.")
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
    if not {"Date","Close"}.issubset(reader.fieldnames or []):
        raise ValueError("Yahoo 가격 CSV에 Date, Close 열이 필요합니다.")
    rows = []
    for line,r in enumerate(reader,start=2):
        try:
            d = date.fromisoformat(r["Date"])
        except (TypeError,ValueError):
            raise ValueError(f"{line}행 거래일을 확인하세요.") from None
        close = _num(r["Close"])
        if close is None and r["Close"] in ("null",""):
            continue
        if close is None or close<=0 or d>date.today():
            raise ValueError(f"{line}행 가격 또는 거래일을 확인하세요.")
        rows.append(dict(date=d.isoformat(),close=close,adj_close=_num(r.get("Adj Close")),volume=_num(r.get("Volume"))))
    if not rows:
        raise ValueError("유효한 종가 행이 없습니다.")
    return _store_prices(ticker,rows,{"status":"Yahoo CSV"},data_dir)


def _yahoo_chart(ticker,period):
    global _last_yahoo_request
    symbol=ticker.replace(".","-")
    url=f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    if period.get("range")=="10y":
        since=date.today()-timedelta(days=4027)
        period={"period1":int(datetime.combine(since,datetime.min.time(),timezone.utc).timestamp()),
                "period2":int(time.time())+86400}
    with _yahoo_request_lock:
        time.sleep(max(0,2-(time.monotonic()-_last_yahoo_request)))
        _last_yahoo_request=time.monotonic()
    r = requests.get(url,params={**period,"interval":"1d","events":"div,splits"},
                     headers={"User-Agent":"DRAKOS/1.0 (personal equity research; Python requests)",
                              "Accept":"application/json"},timeout=(5,18))
    r.raise_for_status()
    chart = r.json().get("chart") or {}
    if chart.get("error") or not chart.get("result"):
        raise ValueError("Yahoo가 이 종목의 가격 이력을 제공하지 않았습니다.")
    payload = chart["result"][0]
    m=payload["meta"]
    if m.get("symbol","").upper()!=symbol or m.get("currency")!="USD":
        raise ValueError("Yahoo 응답의 티커 또는 가격 통화를 확인할 수 없습니다.")
    bars = payload["indicators"]["quote"][0]
    adjusted = (payload["indicators"].get("adjclose") or [{}])[0].get("adjclose",[])
    try:
        zone = ZoneInfo(payload["meta"].get("exchangeTimezoneName","America/New_York"))
    except (KeyError,ValueError):
        zone = timezone.utc
    def local_day(t):
        return datetime.fromtimestamp(t,timezone.utc).astimezone(zone).date().isoformat()
    rows=[]
    for i,t in enumerate(payload.get("timestamp") or []):
        close=_num(bars["close"][i])
        if close is not None and close>0:
            volume=bars.get("volume") or []
            rows.append(dict(date=local_day(t),close=close,adj_close=_num(adjusted[i]) if i<len(adjusted) else None,
                             volume=_num(volume[i]) if i<len(volume) else None))
    if not rows:
        raise ValueError("Yahoo 일별 주가가 없습니다.")
    splits = {local_day(v["date"]):v["numerator"]/v["denominator"] for v in payload.get("events",{}).get("splits",{}).values()
              if v.get("denominator",0)>0 and v.get("numerator",0)>0}
    events=[]
    for v in (payload.get("events",{}).get("dividends") or {}).values():
        amount=_num(v.get("amount"))
        if amount is not None and amount>=0 and v.get("date"):
            events.append(dict(date=local_day(v["date"]),amount=amount,currency=v.get("currency") or m["currency"],
                               type="unclassified"))
    # Yahoo includes the open session in its daily bars before there is a final close.
    regular_end=(m.get("currentTradingPeriod") or {}).get("regular",{}).get("end")
    partial=local_day(regular_end) if regular_end and time.time()<regular_end else ""
    meta = dict(status="Yahoo 조회",splits=splits,partial_session=partial,dividends=sorted(events,key=lambda v:v["date"]),
                dividend_from=rows[0]["date"],dividend_through=rows[-1]["date"])
    if m.get("regularMarketPrice") and m.get("regularMarketTime"):
        dt = datetime.fromtimestamp(m["regularMarketTime"],timezone.utc).astimezone(zone)
        price = m["regularMarketPrice"]
        prev = next((p["close"] for p in reversed(rows) if p["date"]<dt.date().isoformat()),None)
        meta["quote"] = dict(price=price,date=dt.isoformat(),currency=m.get("currency","USD"),
                             change=price-prev if prev else None,change_pct=(price/prev-1)*100 if prev else None)
    return rows,meta


def refresh_prices(ticker,data_dir):
    ticker=_ticker(ticker)
    cached=load_prices(ticker,data_dir)
    if not yahoo_enabled():
        return cached
    history=cached["history"]
    if history and cached.get("split_data_from") and cached.get("dividend_query_version"):
        # Overlap a few sessions so a split or dividend that rebases old bars is detectable.
        start=date.fromisoformat(history[-1]["date"])-timedelta(days=7)
        period={"period1":int(datetime.combine(start,datetime.min.time(),timezone.utc).timestamp()),
                "period2":int(time.time())+86400}
        rows,meta=_yahoo_chart(ticker,period)
        old={r["date"]:r for r in history}
        overlap=[r for r in rows if r["date"] in old]
        changed=any(not math.isclose(r[key],old[r["date"]][key],rel_tol=0.0001)
                    for r in overlap for key in ("close","adj_close")
                    if r[key] is not None and old[r["date"]][key] is not None)
        new_split=any(cached["splits"].get(d)!=v for d,v in meta["splits"].items())
        if overlap and not changed and not new_split:
            return _store_prices(ticker,rows,meta,data_dir)
    rows,meta=_yahoo_chart(ticker,{"range":"10y"})
    meta["dividend_query_version"]=1
    cutoff=(date.today()-timedelta(days=3652)).isoformat()
    rows=[r for r in rows if r["date"]>=cutoff]
    if not rows:
        raise ValueError("최근 10년 안에 확인된 거래 종가가 없습니다.")
    meta["split_data_from"]=rows[0]["date"]
    return _store_prices(ticker,rows,meta,data_dir,full=True)


def _filings(table,cik):
    out = []
    for i,form in enumerate(table.get("form",[])):
        acc = table["accessionNumber"][i]
        doc = table["primaryDocument"][i].split("/")[-1]
        if not doc or not re.fullmatch(r"[\w.%+\-]+",doc):
            continue
        out.append(dict(form=form,date=table["filingDate"][i],report=table["reportDate"][i],
                        accession=acc,url=f"{ARCHIVE}/{int(cik)}/{acc.replace('-','')}/{doc}"))
    return out


def _ix_number(node):
    val = re.sub(r"[,\s$()]", "","".join(node.itertext()))
    if val in {"—","–","-"}:
        return 0.0
    n = _num(val)
    scale=_num(node.get("scale",0))
    if n is not None and scale is not None and scale.is_integer() and abs(scale)<=18:
        return n * 10**int(scale) * (-1 if node.get("sign")=="-" else 1)


def parse_segments(page,filing):
    if isinstance(page,str):
        page=page.encode("utf-8")
    root = etree.HTML(page,parser=etree.HTMLParser(recover=True,huge_tree=True))
    if root is None:
        return []
    contexts = {}
    for ctx in root.iter("xbrli:context"):
        st = next(ctx.iter("xbrli:startdate"),None)
        en = next(ctx.iter("xbrli:enddate"),None)
        if st is None or en is None:
            continue
        dim = [(m.get("dimension").lower(),(m.text or "").strip().split(":")[-1]) for m in ctx.iter("xbrldi:explicitmember") if m.get("dimension")]
        contexts[ctx.get("id")] = ((st.text or "").strip(),(en.text or "").strip(),dim)
    # Never mix geographic totals, product mix, and reportable segments.
    grouped = defaultdict(dict)
    totals = {}
    tags = {x.lower() for x in TAGS["revenue"].split()} | {"revenuesfromexternalcustomers","revenuesfromexternalcustomersattributedtoentityscountryofdomicile"}
    for node in root.iter("ix:nonfraction"):
        tag = node.get("name","").split(":")[-1].lower()
        ctx = contexts.get(node.get("contextref"))
        if tag not in tags or not ctx:
            continue
        st,en,dims = ctx
        span = _days(st,en)
        if en!=filing.get("report") or not (65<=span<=110 or 340<=span<=380 or 165<=span<=200):
            continue
        val = _ix_number(node)
        if val is None or val<0:
            continue
        unit = node.get("unitref","")
        if not dims:
            totals[(st,en,unit)] = val
        if len(dims)!=1:
            continue
        axis,member = dims[0]
        if not any(x in axis for x in ("product","service","businesssegment","operatingsegment","reportablesegment")):
            continue
        if any(x in axis for x in ("risk","concentration","geograph","country")):
            continue
        grouped[(st,en,unit,axis,tag)][member] = val
    valid=[]
    for (st,en,unit,axis,tag),items in grouped.items():
        total = totals.get((st,en,unit))
        if total and len(items)>=2 and abs(total-sum(items.values()))/total<.006:
            valid.append((_days(st,en),"segment" not in axis,axis,st,en,items,total))
    if not valid:
        return []
    span,_,axis,st,en,items,total = min(valid,key=lambda x:(x[0],x[1],x[2]))
    period=f"{st} ~ {en} ({'분기' if span<=110 else '반기' if span<=200 else '연간'})"
    return [dict(name=re.sub(r"(?<=[a-z])(?=[A-Z])"," ",name.removesuffix("Member")),
                 value=value,pct=100*value/total,period=period,source=filing["url"])
            for name,value in sorted(items.items(),key=lambda x:-x[1])]


def store_segments(folder,rows,period_end,replace_equal=True):
    """Publish a reconciled filing without overwriting a newer quarterly breakdown."""
    if not rows:
        return False
    from filing_research import open_store
    path=folder/"segments.csv"
    with open_store(folder.parent) as db:
        db.execute("BEGIN IMMEDIATE")
        periods=[r.get("period","") for r in _csv(path)]
        ends=[dates[-1] for period in periods if (dates:=re.findall(r"\d{4}-\d{2}-\d{2}",period))]
        if ends and (max(ends)>period_end or not replace_equal and max(ends)==period_end):
            return False
        _write_csv(path,SEG_FIELDS,rows)
    return True


def parse_governance(page,filing):
    soup = BeautifulSoup(page,"lxml")
    out = []
    for table in soup.find_all("table"):
        head = " ".join(" ".join(tr.stripped_strings) for tr in table.find_all("tr",limit=4))
        if not re.search(r"beneficial owner|beneficially owned",head,re.I) or not re.search(r"percent|%",table.get_text(" ",strip=True),re.I):
            continue
        for tr in table.find_all("tr"):
            cells = [c.get_text(" ",strip=True) for c in tr.find_all(["td","th"],recursive=False)]
            cells = [c for c in cells if c]
            if len(cells)<2 or not re.search("[a-z]",cells[0],re.I):
                continue
            joined=" ".join(cells[1:])
            percents=re.findall(r"(\d+(?:\.\d+)?)\s*%",joined)
            if len(percents)==1 and 0<float(percents[0])<=100:
                out.append(dict(name=cells[0][:150],role="공시 지분율",value=f"{percents[0]}%",as_of=filing["date"],source=filing["url"]))
    rules = {"의결권":r"\b(?:one|ten|twenty|\d+) votes? (?:per|for each) share\b",
             "이사회 독립성":r"(?:our|the) board (?:has )?determined that.{0,120}(?:independent|independence)",
             "이사회 구성":r"our board (?:of directors )?(?:currently )?(?:consists of|is composed of) (?:\d+|[a-z]+) (?:members|directors)"}
    for label,pat in rules.items():
        for node in soup.find_all(["p","div","span"]):
            if not node.string:
                continue
            sentence=" ".join(str(node.string).split())
            if len(sentence)>900 or not re.search(pat,sentence,re.I):
                continue
            out.append(dict(name=label,role="공시 원문",value=sentence[:600],as_of=filing["date"],source=filing["url"]))
            break
    return out


def parse_form4(content,filing,*,all_transactions=False):
    parser = etree.XMLParser(resolve_entities=False,no_network=True)
    root = etree.fromstring(content,parser)
    if etree.QName(root).localname!="ownershipDocument":
        raise ValueError("Form 4 XML 형식을 확인할 수 없습니다.")
    def val(node,path):
        return (node.findtext(path) or "").strip()
    owners = root.findall("reportingOwner")
    name = ", ".join(val(o,"reportingOwnerId/rptOwnerName") for o in owners)
    owner_ids = sorted(val(o,"reportingOwnerId/rptOwnerCik").lstrip("0") for o in owners)
    titles = []
    for o in owners:
        rel=o.find("reportingOwnerRelationship")
        if rel is not None:
            titles.extend(filter(None,[val(rel,"officerTitle")]))
            for tag,label in (("isDirector","Director"),("isTenPercentOwner","10% owner"),("isOther","Other")):
                if val(rel,tag).lower() in {"true","1"}:
                    titles.append(label)
    rows=[]
    transactions=root.findall(".//nonDerivativeTransaction")
    if all_transactions:transactions+=root.findall(".//derivativeTransaction")
    plan=root.findtext("aff10b5One")
    notes={n.get("id"): " ".join("".join(n.itertext()).split()) for n in root.findall("footnotes/footnote")}
    for tx in transactions:
        code = val(tx,"transactionCoding/transactionCode")
        if not code or (not all_transactions and code not in {"P","S"}):
            continue
        quantity=_num(val(tx,"transactionAmounts/transactionShares/value"))
        price=_num(val(tx,"transactionAmounts/transactionPricePerShare/value"))
        row=dict(date=val(tx,"transactionDate/value"),owner=name,role=", ".join(dict.fromkeys(titles)),
                         code=code,shares=quantity,price=price,amount=quantity*price if quantity is not None and price is not None else None,
                         source=filing["url"],security=val(tx,"securityTitle/value"))
        if all_transactions:
            row.update(accession=filing.get("accession",""),filed=filing["date"],form=filing["form"],
                       kind="deriv" if tx.tag=="derivativeTransaction" else "nonderiv",
                       acquired_disposed=val(tx,"transactionAmounts/transactionAcquiredDisposedCode/value"),
                       direct_indirect=val(tx,"ownershipNature/directOrIndirectOwnership/value"),
                       ownership_nature=val(tx,"ownershipNature/natureOfOwnership/value"),
                       underlying=val(tx,"underlyingSecurity/underlyingSecurityTitle/value"),
                       plan=None if plan is None else plan.strip().lower() in ("true","1"),
                       footnotes=[notes[k] for k in dict.fromkeys(n.get("id") for n in tx.findall(".//footnoteId")) if k in notes])
        rows.append(row)
    return dict(owner_ids=owner_ids,issuer=val(root,"issuer/issuerCik").lstrip("0"),original=val(root,"dateOfOriginalSubmission"),
                filed=filing["date"],form=filing["form"],rows=rows)


def _combine_insiders(reports,cutoff):
    active=[]
    unresolved=False
    for report in sorted(reports,key=lambda x:(x["filed"],x["form"].endswith("/A"))):
        if report.get("other_issuer"):continue
        if report["form"].endswith("/A"):
            prev = [r for r in active if r["owner_ids"]==report["owner_ids"] and r["filed"]==report["original"]]
            if len(prev)!=1:
                unresolved=True
                continue
            # An amendment can restate a subset of the lots in the original.
            affected={(r["date"],r["security"],r["code"]) for r in report["rows"]}
            prior=prev[0]
            if not affected:
                unresolved=True
                continue
            prior["rows"]=[r for r in prior["rows"] if (r["date"],r["security"],r["code"]) not in affected]
        active.append(dict(report))
    rows=[r for f in active for r in f["rows"] if cutoff<=r["date"]<=date.today().isoformat()]
    return sorted(rows,key=lambda r:r["date"],reverse=True), unresolved


def _documents(cik,sub,folder,meta):
    from insider_snapshot import coverage_end
    paths=sub["filings"]
    filings=_filings(paths["recent"],cik)
    cutoff=(date.today()-timedelta(days=1826)).isoformat()
    historical_end=coverage_end(folder.parent,cik)
    scan_from=cutoff
    if historical_end:
        scan_from=max(scan_from,(date.fromisoformat(historical_end)-timedelta(days=7)).isoformat())
        meta["insiders_incremental_from"]=historical_end
    coverage=True
    for archive in paths.get("files",[]):
        if archive["filingTo"]<scan_from:
            continue
        key=archive["name"]
        if not re.fullmatch(r"CIK\d+-submissions-\d+.json",key):
            continue
        frozen=folder/"filings"/key
        try:
            if not frozen.exists():
                _atomic(frozen,_get(f"{SEC}/submissions/{key}"))
            filings.extend(_filings(_read_json(frozen),cik))
        except (requests.RequestException,ValueError):
            coverage=False
    filings.sort(key=lambda x:x["date"],reverse=True)
    meta["filings"]=[f for f in filings if f["form"] in {"10-Q","10-K","20-F","40-F","6-K","DEF 14A","SC 13G","SCHEDULE 13G","SCHEDULE 13D"}][:32]
    for name,forms,parse,fields in (("segments",{"10-Q","10-K","20-F","40-F","6-K"},parse_segments,SEG_FIELDS),
                                   ("governance",{"DEF 14A","20-F","40-F"},parse_governance,GOV_FIELDS)):
        candidates=[f for f in filings if f["form"] in forms][:3]
        for f in candidates:
            if name=="segments" and f["report"] and f["report"]<meta.get("segments_period_end",""):
                continue
            if meta.get(name+"_filing")==f["accession"] and (folder/f"{name}.csv").exists():
                break
            try:
                page=_get(f["url"])
                if name=="segments" and f["form"] in {"10-K","10-Q"}:
                    from roic_filings import ISSUERS, balance_debt
                    if str(cik) in ISSUERS:
                        raw=_csv(folder/"facts.csv")
                        existing=_csv(folder/"supplemental_facts.csv")
                        if not any(r["source"]==f["url"] and r["metric"].startswith("verified_") for r in existing):
                            debt=balance_debt(page,f,cik,raw)
                            if debt:
                                _write_csv(folder/"supplemental_facts.csv",FACT_FIELDS,existing+debt)
                                _write_csv(folder/"fundamentals.csv",FUND_FIELDS,financial_rows(raw+existing+debt,{},meta))
                extracted=parse(page,f)
            except (requests.RequestException,ValueError,etree.Error):
                meta["notes"].append(f"{name} 공시 원문 조회 지연")
                break
            if extracted:
                if name=="segments":
                    if not store_segments(folder,extracted,f["report"]):
                        break
                else:
                    _write_csv(folder/f"{name}.csv",fields,extracted)
                meta[name+"_filing"]=f["accession"]
                if name=="segments":
                    meta["segments_period_end"]=f["report"]
                break
    cache=folder/"insider_filings.json"
    reports=_read_json(cache)
    relevant={f["accession"]:f for f in filings if f["form"] in {"4","4/A","5","5/A"} and f["date"]>=scan_from}
    for acc,f in relevant.items():
        if acc in reports:
            continue
        try:
            content=_get(f["url"])
            from insider_snapshot import record_ownership
            parsed=parse_form4(content,f,all_transactions=True)
            if parsed["issuer"] and parsed["issuer"]!=str(cik).lstrip("0"):
                reports[acc]={**parsed,"other_issuer":True,"rows":[]}
            else:
                record_ownership(folder.parent,cik,f,content,parsed=parsed)
                reports[acc]={**parsed,"rows":[r for r in parsed["rows"] if r["kind"]=="nonderiv" and r["code"] in ("P","S")]}
            if len(reports)%15==0:
                _write_json(cache,reports)
        except requests.RequestException:
            coverage=False
            break
        except (ValueError,etree.Error):
            coverage=False
    _write_json(cache,reports)
    rows,pending=_combine_insiders(list(reports.values()),cutoff)
    complete=coverage and not pending and all(k in reports for k in relevant)
    if rows or complete:
        _write_csv(folder/"insiders.csv",TX_FIELDS,rows)
    meta["insiders_status"]="확인 완료" if complete else "부분 수집"
    if pending:
        meta["notes"].append("일부 정정 공시는 원거래를 특정할 수 없어 합계가 불완전합니다.")
    if not rows and complete and not relevant and sub.get("insiderTransactionForIssuerExists")!=1:
        meta["insiders_status"]="공시 대상·자료 미확인"
    meta["partial"]=not complete or any("조회 지연" in note for note in meta["notes"])


def _prepare_company(ticker,cik,facts,sub,folder):
    from sec_bulk import verify_companyfacts
    if not sec_submission_matches(sub,ticker,cik,folder.parent):
        raise ValueError("SEC 발행사와 티커가 일치하지 않아 수집을 중단했습니다.")
    if facts is not None:
        verify_companyfacts(facts,cik,sub)
    asml_delayed=False
    if _cik(cik)=="937966":
        from asml_filings import refresh
        try:
            refresh(_filings(sub["filings"]["recent"],cik),folder,_get,_csv,_write_csv,FACT_FIELDS)
        except (requests.RequestException,ValueError):
            asml_delayed=True
    from statement_revenue import live_observations,observations as statement_sales
    if facts is None:
        rows=_csv(folder/"facts.csv")
    else:
        rows=extract_facts(facts,cik)
        rows.extend(live_observations(facts,cik,folder.parent))
        from shareholder import collect as collect_shareholder
        collect_shareholder(facts,cik,folder)
        from roic_filings import statement_observations
        rows.extend(statement_observations(cik,folder.parent,rows))
        if rows:
            _write_csv(folder/"facts.csv",FACT_FIELDS,rows)
    rows += _csv(folder/"supplemental_facts.csv")+statement_sales(folder.parent,cik)
    meta=_read_json(folder/"metadata.json")
    # Multi-class issuers, depositary receipts and non-USD statements need class/FX-specific denominators.
    has_single_class=len(sub.get("tickers",[]))==1
    meta.update(name=sub.get("name"),sic=sub.get("sic"),industry=sub.get("sicDescription"),fiscal_year_end=sub.get("fiscalYearEnd"),
                ordinary_single_class=bool(has_single_class and any(f=="10-K" for f in sub["filings"]["recent"]["form"])),
                notes=[],insiders_status=meta.get("insiders_status","수집 대기"))
    if not meta["ordinary_single_class"]:
        meta["notes"].append("주식 종류별 발행수·예탁비율·환율 검증 전인 배수는 비워 둡니다.")
    if asml_delayed:
        meta["notes"].append("ASML 분기 6-K 첨부 재무제표 조회 지연")
    if facts is None:
        meta["notes"].append("SEC 표준 XBRL 미제공 · EDGAR 개별 공시에서 자료를 확인합니다.")
    latest=_filings(sub["filings"]["recent"],cik)
    _refresh_listing_cover(ticker,cik,folder,latest)
    from fiscal_periods import FIELDS as PERIOD_FIELDS,submissions as annual_submissions
    reports=annual_submissions(cik,sub["filings"]["recent"])
    if reports:
        annual_path=folder/"annual_filings.csv"
        by_accession={r["accession"]:r for r in _csv(annual_path)}
        by_accession.update({r["accession"]:r for r in reports})
        _write_csv(annual_path,PERIOD_FIELDS,by_accession.values())
    meta["filings"]=[f for f in latest if f["form"] in {"10-Q","10-K","20-F","40-F","6-K","DEF 14A"}][:32]
    meta["updated_at"]=datetime.now(timezone.utc).isoformat()
    _write_json(folder/"metadata.json",meta)
    if facts is not None or not (folder/"fundamentals.csv").is_file():
        _write_csv(folder/"fundamentals.csv",FUND_FIELDS,financial_rows(rows,{},meta))
    return meta


def sync_company(ticker,name,cik,data_dir):
    ticker=_ticker(ticker)
    cik=_cik(cik)
    folder=_dir(ticker,cik,data_dir)
    sub=json.loads(_get(f"{SEC}/submissions/CIK{int(cik):010d}.json"))
    try:
        facts=json.loads(_get(f"{SEC}/api/xbrl/companyfacts/CIK{int(cik):010d}.json"))
        if not isinstance(facts,dict):
            raise ValueError("SEC 재무 응답 형식이 올바르지 않습니다.")
    except requests.HTTPError as exc:
        if exc.response is None or exc.response.status_code!=404:
            raise
        facts=None
    meta=_prepare_company(ticker,cik,facts,sub,folder)
    from guidance import refresh as refresh_guidance
    try:
        refresh_guidance(cik,sub,folder,_get)
    except (requests.RequestException,ValueError):
        meta["notes"].append("최근 실적발표 가이던스 원문 조회 지연")
    _refresh_class_shares(cik,sub,folder)
    _refresh_listing_cover(ticker,cik,folder,_filings(sub["filings"]["recent"],cik),online=True)
    if any(r["ticker"]==ticker and r["currency"]=="EUR" for r in _csv(BASE/"valuation_units.csv")):
        try:
            _refresh_eurusd(data_dir)
        except (requests.RequestException,ValueError):
            meta["notes"].append("ECB 환율은 마지막 저장분을 사용합니다.")
    _documents(cik,sub,folder,meta)
    _write_json(folder/"metadata.json",meta)
    return load_company(ticker,cik,data_dir)


def _stored_quarters(path_rows):
    rows = _numbers(path_rows,("revenue","operating_income","operating_margin","roic",
                               "quarter_close","market_cap","per","pbr","psr"))
    for row in rows:
        row.setdefault("price_date","")
        row.setdefault("fundamentals_date","")
        row.setdefault("fundamentals_source","")
        row.setdefault("fundamentals_filed","")
        present = any(row[k] is not None for k in ("quarter_close","market_cap","per","pbr","psr"))
        if not row.get("valuation_status"):
            row["valuation_status"] = ("저장된 분기 자료" if row["price_date"] else "저장된 배수 · 가격 기준일 미기록") if present else "분기 말 거래일 종가 없음"
        for key in ("per","pbr","psr"):
            if not row.get(key+"_status"):
                row[key+"_status"] = "" if row[key] is not None else "저장된 배수 산출 근거 없음" if present else row["valuation_status"]
    return rows


def attach_per_review(rows,ticker,cik,data_dir):
    flags={r['day']:r for r in _csv(Path(data_dir)/'per_review_flags.csv') if r['ticker']==ticker and r['cik']==str(cik or '').lstrip('0')}
    latest=next((r for r in flags.values() if r.get('current')=='1'),None)
    for row in rows:
        day=row.get('price_date','')
        flag=flags.get(day) or (latest if latest and latest['day']<day else None)
        if (flag and flag['start']==row.get('per_start') and flag['end']==row.get('per_fundamentals_date') and
                flag.get('filed','')==row.get('per_fundamentals_filed','') and flag['currency']==row.get('currency') and
                float(flag['income'])==row.get('per_denominator')):
            row['per_review']={'reference':float(flag['reference']),'method':flag['method'],'sources':flag['sources'].split(' | ')}


def load_company(ticker,cik,data_dir,prices=None):
    folder=_dir(ticker,cik,data_dir)
    meta=_read_json(folder/"metadata.json")
    meta.setdefault("notes",[])
    meta.setdefault("filings",[])
    meta.setdefault("insiders_status","수집 대기")
    prices=dict(prices) if prices is not None else load_prices(ticker,data_dir)
    _valuation_inputs(ticker,meta,prices,data_dir)
    from financial_snapshot import disclosure_availability,historical,reported_results,valuation_facts
    from sec_bulk import snapshot_path
    bulk_available=bool(cik and snapshot_path(data_dir,cik).is_file())
    current={}
    if prices.get("history") or (folder/"shareholder_successions.csv").is_file():
        facts,index=valuation_facts(cik,data_dir)
        valuation_meta={**index,**meta}
        fundamentals=financial_rows(facts,prices,valuation_meta)
        current=latest_valuation(facts,prices,valuation_meta,cik,data_dir)
        if index:
            meta["financials_through"]=fundamentals[-1]["date"] if fundamentals else index["last_period"]
            meta["financials_source"]=f"{SEC}/api/xbrl/companyfacts/CIK{int(cik):010d}.json"
            if not meta.get("updated_at"):
                meta["updated_at"]=index["last_filed"]
    else:
        from statement_revenue import observations as statement_sales
        facts=_csv(folder/"facts.csv")+_csv(folder/"supplemental_facts.csv")+statement_sales(data_dir,cik)
        if bulk_available:
            fundamentals=historical(ticker,cik,data_dir,prices,meta,facts)
        elif facts and (folder/"facts.csv").exists():
            fundamentals=financial_rows(facts,prices,meta)
            if len(fundamentals)<39 and (Path(data_dir)/"financials_10y.zip").is_file():
                fundamentals=historical(ticker,cik,data_dir,prices,meta,facts)
        else:
            fundamentals=historical(ticker,cik,data_dir,prices,meta,facts)
    if not (folder/"facts.csv").is_file():
        saved=_stored_quarters(_csv(folder/"fundamentals.csv"))
        by_period={r["date"]:r for r in fundamentals}
        for row in saved:
            if row["date"] not in by_period or (not prices.get("history") and not facts and not bulk_available):
                by_period[row["date"]]=row
        fundamentals=[by_period[d] for d in sorted(by_period)]
    if not fundamentals:
        fundamentals=_stored_quarters(_csv(folder/"fundamentals.csv"))
    attach_per_review([current,*fundamentals],ticker,cik,data_dir)
    from diligence_financials import apply_review, saved
    apply_review([current,*fundamentals],saved(data_dir,ticker,cik))
    if current.get("price_date"):
        apply_review([current],saved(data_dir,ticker,cik,latest=True))
    reported=[]
    availability={}
    if not fundamentals and cik:
        if not prices.get("history"):
            facts,_=valuation_facts(cik,data_dir)
        from sec_bulk import consolidated_profit
        total_profit=consolidated_profit(data_dir,cik)
        if total_profit and not any(r.get("start") and r["metric"] in {"revenue","operating_income","income"} for r in facts):
            reported=reported_results(total_profit)+reported_results(facts)
        else:
            reported=reported_results([*facts,*total_profit])
    if not fundamentals and not reported:
        reported,availability=disclosure_availability(data_dir,ticker,cik)
    if reported:
        last_report=max(reported,key=lambda r:(r["end"],r["filed"]))
        meta["financials_through"]=last_report["end"]
        meta["financials_source"]=last_report["source"]
    meta.pop("class_observations",None)
    meta.pop("cover_counts",None)
    from insider_snapshot import supplement
    insiders=supplement(cik,_numbers(_csv(folder/"insiders.csv"),("price","shares","amount")),meta,data_dir)
    from shareholder import profile as shareholder_profile
    shareholder=shareholder_profile(ticker,cik,data_dir,prices,fundamentals)
    return dict(fundamentals=fundamentals,reported_results=reported,financial_availability=availability,
                current_valuation=current,shareholder=shareholder,segments=_numbers(_csv(folder/"segments.csv"),("value","pct")),
                governance=_csv(folder/"governance.csv"),insiders=insiders,metadata=meta)
