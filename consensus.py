"""Read displayed analyst estimates. Preserve forecast period, currency, source, and accounting basis."""
import calendar
import csv
import io
import json
import zipfile
import logging
import math
import re
import threading
import time
from collections import deque
from functools import lru_cache
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import requests
from lxml import html
from market_data import _write_json, _read_json, _ticker
import consensus_retry as retry

LOG=logging.getLogger(__name__)
BI="https://markets.businessinsider.com"
ANNUAL_METRICS={"Revenue":"revenue","EBIT":"operating_income","Net Profit":"net_income","EPS":"eps",
                "EPS (GAAP)":"eps_gaap","Book Value per Share":"bvps","Shareholder’s Equity":"equity","P/E Ratio":"per"}
COMMON_INCOME_LABELS=("Net Income Available to Common Shareholders","Net Income Attributable to Common Stockholders",
                      "Net Income Available to Common Stockholders","Net Income Attributable to Common Shareholders",
                      "Net Income to Common Shareholders","Net Income Available to Ordinary Shareholders")
ANNUAL_METRICS.update(dict.fromkeys(COMMON_INCOME_LABELS,"net_income_common"))
UNIT_METRICS={"revenue","operating_income","net_income","net_income_common","equity"}
PRIORITY="PENG MU AXTI LRCX NVDA AAPL EWBC EQIX SBLK FSLR ANDE AMAT AVGO ASML AMZN MSFT META AMD GOOG GOOGL TSLA INTC PLTR COST".split()
SCHEMA=3
YAHOO_ABSENT_NOTE="최근 재조회에서 추정 표 없음 · 마지막 관측값"


def strings(node):
    return " ".join(node.text_content().split())


def cells(table):
    return [[strings(c) for c in r.xpath("./th|./td")] for r in table.xpath(".//tr")]


def number(text):
    value=str(text or "").strip().replace(",","").replace("−","-")
    match=re.fullmatch(r"([-+]?(?:\d+(?:\.\d+)?|\.\d+))\s*([KMBT]?)",value)
    if not match: return None
    result=float(match[1])*{"":1,"K":1e3,"M":1e6,"B":1e9,"T":1e12}[match[2]]
    return result if math.isfinite(result) else None


def row(year,frequency,period,currency,provider,source):
    return dict(year=year,frequency=frequency,period_end=period,currency=currency,provider=provider,
                source=source,asof=date.today().isoformat(),asof_kind="조회일",metric_sources={},metric_basis={},
                metric_counts={},ranges={})


def add(out,key,value,basis):
    if value is not None:
        out[key]=value
        out["metric_sources"][key]=out["source"]
        out["metric_basis"][key]=basis


def matched_title(doc,ticker):
    title=" ".join(doc.xpath("//h1//text()|//title/text()")).upper()
    return bool(re.search(r"(?<![A-Z0-9.-])"+re.escape(ticker.upper())+r"(?![A-Z0-9.-])",title))


def factset(body,ticker,url):
    doc=html.fromstring(body)
    if not matched_title(doc,ticker): return []
    headings=[(h,re.search(r"Estimates\s*\*?\s+in\s+([A-Z]{3})\b",strings(h))) for h in doc.xpath("//h2")]
    source="FactSet · Markets Insider"
    for heading,match in headings:
        if not match: continue
        tables=heading.xpath("following::table[position()<=2]")
        if len(tables)<2: continue
        grid,dates=map(cells,tables)
        if not grid or "Revenue" not in {r[0] for r in grid if r}: continue
        if not re.search(r"Average Estimates in Million",strings(tables[0].getparent().getparent()),re.I): continue
        date_options={};periods={}
        for i,title in enumerate(dates[0] if dates else []):
            stamp=re.fullmatch(r"(?:Current|Next) (Year|Quarter) ending (\d\d/\d\d/\d\d)",title)
            if stamp:
                d=datetime.strptime(stamp[2],"%m/%d/%y").date()
                periods[i]=(stamp[1],d)
                if stamp[1]=="Year":date_options.setdefault(d.year,set()).add(d.isoformat())
        details={};counts={};metric=None
        for line in dates[1:]:
            if not line:continue
            if line[0] in ("Revenue Estimates","Earnings Estimates"):
                metric="revenue" if line[0]=="Revenue Estimates" else "eps"
            elif line[0]=="No. of Analysts" and metric:
                for i,cell in enumerate(line[1:],1):
                    if i in periods and cell.isdigit() and int(cell)>0:counts[metric,*periods[i]]=int(cell)
            elif line[0]=="Average Estimate" and metric:
                for i,cell in enumerate(line[1:],1):
                    numeric,_,unit=cell.rpartition(" ")
                    v=number(numeric)
                    if i in periods and v is not None and re.fullmatch("[A-Z]{3}",unit):
                        details[metric,*periods[i]]=(v,unit)
        # The caption sometimes says EUR while the dated cells explicitly quote CNY.
        # Resolve a mismatch only by matching a numeric annual cell for the same period and metric.
        units={unit for v,unit in details.values()}
        proved=set();matches={};metric_ends={}
        for idx,label in enumerate(grid[0]):
            if not label.isdigit():continue
            for line in grid[1:]:
                metric=ANNUAL_METRICS.get(line[0]) if line else None
                if metric not in {"eps","revenue"} or idx>=len(line):continue
                value=number(line[idx])
                for (key,freq,d),(v,unit) in details.items():
                    if freq=="Year" and key==metric and str(d.year)==label and value is not None and value!=0 and abs(value-v)<.0051:
                        proved.add(unit)
                        matches.setdefault(d.year,set()).add(d.isoformat())
                        metric_ends.setdefault((d.year,metric),set()).add(d.isoformat())
        ends={}
        for y,options in date_options.items():
            compatible=matches.get(y) or options
            if len(compatible)==1:ends[y]=next(iter(compatible))
        caption=match[1]
        currency=caption if not units or units=={caption} else next(iter(proved)) if len(proved)==1 and proved==units else None
        result=[]
        for (metric,freq,d),(value,unit) in details.items():
            # Some providers use calendar quarter dates for every issuer. Require a fiscal quarter-end month.
            if freq!="Quarter" or not any((d.month-int(end[5:7]))%3==0 for end in ends.values()):continue
            q=next((r for r in result if r["period_end"]==d.isoformat() and r["currency"]==unit),None)
            if q is None:
                q=row(d.year,"quarter",d.isoformat(),unit,source,url);result.append(q)
                q["currency_basis"]="기간별 추정 셀의 명시 통화"
                q["period_basis"]="제공처의 예상 결산월 · 공시된 분기 종료일은 달라질 수 있음"
            add(q,metric,value*(1e6 if metric=="revenue" else 1),"FactSet 분기 매출 평균" if metric=="revenue" else "FactSet 분기 EPS 평균 · 조정 기준 가능")
            if (metric,freq,d) in counts:q["metric_counts"][metric]=counts[metric,freq,d]
        for i,label in enumerate(grid[0]):
            if not currency or not re.fullmatch(r"20\d\d",label): continue
            year=int(label)
            r=row(year,"annual",ends.get(year),currency,source,url)
            r["currency_basis"]="기간별 셀과 연간표의 수치·통화 대조" if proved else "제공처 연간표의 통화 표시"
            for line in grid[1:]:
                if i>=len(line) or line[0] not in ANNUAL_METRICS: continue
                key=ANNUAL_METRICS[line[0]]
                value=number(line[i])
                if value is None: continue
                if key in UNIT_METRICS: value*=1e6
                basis={"operating_income":"FactSet EBIT · 이자·법인세 차감 전 이익, 공시 영업이익과 정의 차이 가능",
                       "net_income_common":"FactSet 보통주 귀속 순이익 · "+line[0],
                       "net_income":"FactSet Net Profit 평균 · 제공처 표기, GAAP 조정 여부 별도 확인",
                       "eps":"FactSet EPS 평균 · 조정 기준 가능","eps_gaap":"FactSet GAAP EPS 평균",
                       "per":"FactSet에 게시된 예상 P/E","bvps":"FactSet 예상 주당순자산","equity":"FactSet 예상 주주지분"}.get(key,"FactSet 평균 매출")
                add(r,key,value,basis)
                if ends.get(year) and metric_ends.get((year,key))=={ends[year]}:
                    r.setdefault("metric_currency_basis",{})[key]="연간 값이 동일 통화·기간의 개별 추정 셀과 일치"
                    n=counts.get((key,"Year",date.fromisoformat(ends[year])))
                    if n:r["metric_counts"][key]=n
            if any(k in r for k in ("revenue","operating_income","net_income","net_income_common","eps")):result.append(r)
        return result
    return []


@lru_cache(maxsize=4)
def _ciks(path,version):
    with path.open(encoding="utf-8-sig",newline="") as stream:
        return {r["ticker"]:r["cik"] for r in csv.DictReader(stream)}


def _same_issuer(raw,cik,name=""):
    if cik and raw.get("cik"):return str(cik).lstrip("0")==str(raw["cik"]).lstrip("0")
    return not name or not raw.get("company_name") or raw["company_name"].casefold()==name.casefold()


def reported_units(data,ticker,end,value):
    path=Path(data)/"universe.csv"
    if not path.is_file() or not value or value<=0:return None
    cik=_ciks(path,path.stat().st_mtime_ns).get(ticker)
    if not cik:return None
    local=Path(data)/cik/"facts.csv"
    package=Path(data)/"financials_10y.zip"
    def currencies(stream):
        units=set()
        for r in csv.DictReader(stream):
            if r["metric"]!="revenue" or r["end"]!=end or not r.get("start"):continue
            days=(date.fromisoformat(r["end"])-date.fromisoformat(r["start"])).days
            if 349<=days<=379 and abs(float(r["value"])/value-1)<.015:units.add(r["currency"])
        return units
    units=set()
    from statement_revenue import observations
    verified=observations(data,cik)
    exact={r["currency"] for r in verified if r["end"]==end and
           349<=(date.fromisoformat(end)-date.fromisoformat(r["start"])).days<=379 and abs(float(r["value"])/value-1)<.015}
    if len(exact)==1:return exact.pop()
    if local.is_file():
        with local.open(encoding="utf-8-sig",newline="") as f:units=currencies(f)
    if not units and package.is_file():
        with zipfile.ZipFile(package) as z:
            member=cik+"/facts.csv"
            if member in z.NameToInfo:
                with z.open(member) as f:units=currencies(io.TextIOWrapper(f,encoding="utf-8-sig"))
    return units.pop() if len(units)==1 else None


def spglobal(body,ticker,url,data=None):
    doc=html.fromstring(body)
    if not matched_title(doc,ticker): return []
    for table in doc.xpath("//table"):
        grid=cells(table)
        if not grid or "Fiscal Year" not in grid[0]: continue
        values={r[0]:r for r in grid if r}
        if "Period Ending" not in values: continue
        # This is the currency of the financial forecast, not necessarily the share quotation.
        section=table.xpath("ancestor::section[1]") or table.xpath("ancestor::*[position()<=2][last()]")
        neighborhood=strings(section[0]).split("Fiscal Year",1)[0][-450:] if section else ""
        cur=re.search(r"(?i:Currency|values|figures|amounts)\s+(?:are\s+)?in\s+([A-Z]{3})\b",neighborhood)
        currency=cur[1] if cur else None
        if not currency and data and "Revenue" in values:
            for i in reversed(range(len(grid[0]))):
                if not re.fullmatch(r"FY\s*20\d\d",grid[0][i]):continue
                try:
                    end=datetime.strptime(values["Period Ending"][i],"%b %d, %Y").date().isoformat()
                    currency=reported_units(data,ticker,end,number(values["Revenue"][i]))
                except (ValueError,IndexError):
                    continue
                if currency:break
        if not currency:continue
        result=[]
        for i,h in enumerate(grid[0]):
            stamp=re.fullmatch(r"FY\s*(20\d\d)E",h)
            if not stamp: continue
            try:period=datetime.strptime(values["Period Ending"][i],"%b %d, %Y").date().isoformat()
            except (IndexError,ValueError):continue
            r=row(int(stamp[1]),"annual",period,currency,"S&P Global Market Intelligence · Stock Analysis",url)
            r["period_basis"]="provider_fiscal_year"
            r["currency_basis"]="제공처 표기" if cur else "동일 표의 결산일·실제 매출을 SEC 공시통화와 대조"
            for field,key in (("Revenue","revenue"),("Operating Income","operating_income"),("Net Income","net_income"),("EPS","eps"),("Forward PE","per")):
                line=values.get(field,[])
                if i<len(line):
                    add(r,key,number(line[i]),"Non-GAAP 조정 EPS 기준" if key in {"per","eps"} else "S&P Global 제공 "+field+" 컨센서스")
            for field in COMMON_INCOME_LABELS:
                line=values.get(field,[])
                if i<len(line):
                    add(r,"net_income_common",number(line[i]),"S&P Global 보통주 귀속 순이익 · "+field)
            if "No. Analysts" in values and i<len(values["No. Analysts"]):
                n=number(values["No. Analysts"][i])
                if n:r["analysts"]=int(n)
            if any(k in r for k in ("revenue","operating_income","net_income","net_income_common","eps")):result.append(r)
        return result
    return []


def _yahoo_cells(doc,ticker):
    """Read the data embedded by this same page; bind it to the requested security."""
    out={}
    for el in doc.xpath('//script[@type="application/json" and @data-url]'):
        addr=urlsplit(el.get("data-url"))
        if addr.hostname not in {"query1.finance.yahoo.com","query2.finance.yahoo.com"} or addr.path!="/v10/finance/quoteSummary/"+ticker:continue
        try:
            payload=json.loads(json.loads(el.text)["body"])["quoteSummary"]["result"][0]
        except (AttributeError,TypeError,ValueError,KeyError,IndexError):continue
        if not isinstance(payload,dict) or (payload.get("price") or {}).get("symbol",ticker)!=ticker:continue
        for slot in (payload.get("earningsTrend") or {}).get("trend",[]):
            if not isinstance(slot,dict) or slot.get("period") not in {"0q","+1q","0y","+1y"}:continue
            try:end=date.fromisoformat(slot["endDate"])
            except (ValueError,TypeError,KeyError):continue
            for metric,block,unit_field in (("revenue","revenueEstimate","revenueCurrency"),("eps","earningsEstimate","earningsCurrency")):
                data=slot.get(block) or {};avg=data.get("avg") or {};unit=data.get(unit_field)
                if not isinstance(unit,str) or not re.fullmatch("[A-Z]{3}",unit):continue
                if number(avg.get("fmt")) is not None:out[slot["period"],metric]=(end,unit,number(avg["fmt"]))
    return out


def yahoo(body,ticker,url):
    doc=html.fromstring(body)
    if not matched_title(doc,ticker):return []
    found={};embedded=_yahoo_cells(doc,ticker)
    for table in doc.xpath("//table"):
        title=table.xpath("preceding::h3[1]")
        metric={"Revenue Estimate":"revenue","Earnings Estimate":"eps"}.get(strings(title[0]) if title else "")
        if not metric:continue
        grid=cells(table)
        if not grid:continue
        cur=re.search(r"Currency in ([A-Z]{3})",grid[0][0])
        if not cur:continue
        vals={r[0]:r for r in grid[1:] if r}
        for i,label in enumerate(grid[0][1:],1):
            stamp=re.search(r"\((.*?)\)",label)
            if not stamp:continue
            if "Year" in label and re.fullmatch(r"20\d\d",stamp[1]):
                freq,year,end="annual",int(stamp[1]),None
            elif "Qtr." in label:
                try:d=datetime.strptime(stamp[1],"%b %Y").date()
                except ValueError:continue
                freq,year,end="quarter",d.year,d.replace(day=calendar.monthrange(d.year,d.month)[1]).isoformat()
            else:continue
            values=vals.get("Avg. Estimate",[])
            avg=number(values[i]) if i<len(values) else None
            if avg is None:continue
            unit=cur[1];currency_note="Yahoo 추정 표 머리글의 통화"
            slot=("0" if label.startswith("Current ") else "+1" if label.startswith("Next ") else "")+("q" if freq=="quarter" else "y")
            record=embedded.get((slot,metric))
            if record:
                stamp,field_unit,display=record
                if display==avg and stamp.year==year and (freq=="annual" or stamp.isoformat()[:7]==end[:7]):
                    unit=field_unit;end=stamp.isoformat()
                    currency_note=(f"Yahoo 표 머리글 {cur[1]} · 동일 금액·기간 추정 데이터의 명시 통화 {unit}")
            r=found.setdefault((freq,year,end,unit),row(year,freq,end,unit,"Yahoo Finance · 애널리스트 추정치",url))
            r.setdefault("metric_currency_basis",{})[metric]=currency_note
            r.setdefault("display_currencies",{})[metric]=cur[1]
            if freq=="quarter":r["period_basis"]="제공처의 결산월 · 해당 월말로 표시"
            add(r,metric,avg,"Yahoo 평균 매출" if metric=="revenue" else "Yahoo 평균 EPS · 조정 기준 가능")
            counts=vals.get("No. of Analysts",[])
            n=number(counts[i]) if i<len(counts) else None
            if n and n>0:r["metric_counts"][metric]=int(n)
            bounds={}
            for src,key in (("Low Estimate","low"),("High Estimate","high")):
                line=vals.get(src,[])
                if i<len(line) and number(line[i]) is not None:bounds[key]=number(line[i])
            if bounds:r["ranges"][metric]=bounds
    return list(found.values())


def _revenue_observation(row):
    value=row.get("revenue");source=row.get("metric_sources",{}).get("revenue")
    if not isinstance(value,(float,int)) or not math.isfinite(value) or value<0 or not isinstance(source,str) or urlsplit(source).scheme!="https":return None
    bounds=row.get("ranges",{}).get("revenue") or {}
    specific=row.get("metric_currency_basis",{}).get("revenue")
    return dict(provider=row["provider"],source=source,asof=row["asof"],asof_kind=row.get("asof_kind","조회일"),
                value=value,currency=row["currency"],period_end=row.get("period_end"),basis=row.get("metric_basis",{}).get("revenue"),
                currency_basis=specific or row.get("currency_basis") or "제공처 추정 표의 통화 표기",
                dated_currency=bool(specific and ("연간 값" in specific or "동일 금액" in specific)),
                analysts=row.get("metric_counts",{}).get("revenue"),status=YAHOO_ABSENT_NOTE if row.get("source_status")=="table_absent" else None,
                **{k:bounds[k] for k in ("low","high") if k in bounds})


@lru_cache(maxsize=2)
def _reviewed_revenues(path,mtime):
    with path.open(encoding="utf-8-sig",newline="") as f:
        reviews={}
        for r in csv.DictReader(f):
            key=r["frequency"],int(r["year"]),r["currency"],float(r["value"]),r["source"],r["observed"]
            if r["metric"]=="revenue":reviews.setdefault(r["ticker"],{})[key]=r
        return reviews


def _guard_reviewed_revenues(data,ticker,asof,records):
    """A previously disputed observation remains disputed when an archive contains only that source."""
    if not data:return records
    path=Path(data)/"consensus_unit_reviews.csv"
    if not path.is_file():return records
    reviews=_reviewed_revenues(path,path.stat().st_mtime_ns).get(ticker)
    if not reviews:return records
    result=[]
    for original in records:
        src=original.get("metric_sources",{}).get("revenue")
        observed=original.get("metric_dates",{}).get("revenue") or original.get("asof")
        key=original.get("frequency"),original.get("year"),original.get("currency"),original.get("revenue"),src,observed
        rec=reviews.get(key)
        if not rec or rec["reviewed"]>asof.isoformat():
            result.append(original);continue
        row=dict(original);row.pop("revenue",None)
        for field in ("metric_sources","metric_basis","metric_counts","metric_dates","ranges"):
            row[field]={k:v for k,v in row.get(field,{}).items() if k!="revenue"}
        reason="이 날짜의 제공처 매출 관측값은 통화·단위를 확인하지 못해 차트와 매출 기반 계산을 보류했습니다."
        row["metric_status"]={**row.get("metric_status",{}),"revenue":reason}
        prev=original.get("metric_comparisons",{}).get("revenue",{})
        obs=[dict(o) for o in prev.get("observations",[])] or [_revenue_observation(original)]
        for o in obs:
            o.pop("dated_currency",None)
            o["selected"]=False
            if o["source"]==src:o.update(status="발표 통화·규모 재확인 필요",evidence_source=rec["evidence_source"])
        row["metric_comparisons"]={**row.get("metric_comparisons",{}),"revenue":dict(status="unit_unverified",reason=reason,
                                        selection="withheld",observations=obs)}
        result.append(row)
    return result


def _filing_reference(data,cik,asof):
    if not data or not cik:return {}
    from fiscal_periods import headers
    from market_data import _csv
    allowed=[r for r in headers(cik,data) if r["precision"]=="day" and r["filed"]<=asof.isoformat()]
    if not allowed:return {}
    filing=max(allowed,key=lambda r:(r["end"],r["filed"]))
    accession=filing["accession"]
    source=f"https://www.sec.gov/Archives/edgar/data/{str(cik).lstrip('0')}/{accession.replace('-','')}/{accession}-index.htm"
    ref=dict(end=filing["end"],filed=filing["filed"],source=source)
    candidates=[r for r in _csv(Path(data)/str(cik).lstrip("0")/"forecast_supplement.csv") if r["metric"]=="revenue"
                and r["end"]==filing["end"] and r["filed"]<=asof.isoformat() and r.get("start")
                and 349<=(date.fromisoformat(r["end"])-date.fromisoformat(r["start"])).days<=379]
    if candidates:
        f=max(candidates,key=lambda r:r["filed"])
        ref.update(currency=f["currency"],revenue=float(f["value"]),source=f["source"])
    return ref


def _compare_revenue(row,observations,reference):
    observations=list({o["source"]:o for o in observations}.values())
    if len(observations)<2:return
    source=row.get("metric_sources",{}).get("revenue")
    ends=[date.fromisoformat(o["period_end"]) for o in observations if o.get("period_end")]
    units={o["currency"] for o in observations}
    values=[o["value"] for o in observations]
    low=min(values);high=max(values);change=100*(high/low-1) if low>0 else None
    if ends and (max(ends)-min(ends)).days>8:
        status="different_period";reason="제공처의 종료일이 달라 같은 기간의 매출로 비교할 수 없습니다."
    elif len(units)>1:
        status="different_currency";reason="제공처가 서로 다른 통화로 발표했습니다. 각 원금액과 표시 통화를 보존했습니다."
    elif low>0 and high/low>=100:
        status="unit_unverified";reason="동일 통화 표기의 매출액이 100배 이상 달라 단위를 확인해야 합니다."
        confirmed=[o for o in observations if o["dated_currency"] and not o.get("status")]
        if len(confirmed)==1 and confirmed[0]["currency"]==row["currency"]:
            chosen=confirmed[0]
            if chosen["source"]!=source:
                source=chosen["source"];row["revenue"]=chosen["value"];row["metric_sources"]["revenue"]=source
                row["metric_basis"]["revenue"]=chosen["basis"];row["metric_dates"]["revenue"]=chosen["asof"]
                for k in ("metric_counts","ranges"):row[k].pop("revenue",None)
                if chosen["analysts"]:row["metric_counts"]["revenue"]=chosen["analysts"]
                bounds={k:chosen[k] for k in ("low","high") if k in chosen}
                if bounds:row["ranges"]["revenue"]=bounds
            reason+=" 기간·금액·통화가 해당 제공처의 상세 셀과 일치하는 값을 사용했습니다."
        else:
            source=None
            row.pop("revenue",None)
            for attr in ("metric_sources","metric_basis","metric_dates","metric_counts","ranges"):
                row.get(attr,{}).pop("revenue",None)
            reason+=" 차트와 매출 기반 계산을 보류했습니다."
            row.setdefault("metric_status",{})["revenue"]=reason
    elif (change is None and high!=low) or (change is not None and change>=25):
        status="divergent";reason="동일 통화로 표시한 제공처별 매출 추정치에 차이가 있습니다. 차트는 선택된 출처를 사용합니다."
    else:return
    comparison=dict(status=status,reason=reason,selection="primary" if source else "withheld",observations=observations)
    if status=="divergent" and change is not None:comparison["difference_pct"]=round(change,2)
    if source and status!="different_period" and row["frequency"]=="annual" and any(not o["period_end"] for o in observations):
        comparison["reason"]+=" 종료일이 없는 관측값은 제공처 연도 표기로 대응했습니다."
        selected=next((o for o in observations if o["source"]==source),None)
        if selected and not selected["period_end"]:row["period_end"]=None
    if reference:
        report=reference()
        if report:
            comparison["filing_reference"]=report
            if status=="unit_unverified" and report.get("revenue") is not None:
                comparison["reason"]+=f" {report['end']} 공시 연결 매출은 {report['currency']} {report['revenue']:,.0f}입니다."
            for o in observations:o["evidence_source"]=report["source"]
    for o in observations:
        o["selected"]=o["source"]==source
        o.pop("dated_currency",None)
        if status=="unit_unverified" and not o["selected"]:
            o["status"]=" · ".join(x for x in (o.get("status"),"발표 통화·규모 재확인 필요") if x)
    row.setdefault("metric_comparisons",{})["revenue"]=comparison


def merge(groups,reference=None):
    result={}
    comparisons={}
    for rows in groups:
        for original in rows:
            data=original
            if original.get("provider","").startswith("FactSet"):
                rounded={k for k in UNIT_METRICS if original.get(k)==0}
                if rounded:
                    data={k:v for k,v in original.items() if k not in rounded}
                    for attr in ("metric_sources","metric_basis","metric_counts","ranges"):
                        data[attr]={k:v for k,v in original[attr].items() if k not in rounded}
                    data["metric_status"]={k:"제공처에 백만 단위 0으로 반올림 게시 · 원단위 미확인" for k in rounded}
            # Annual estimates may specify a fiscal year without the day of the reporting month.
            key=(data["frequency"],data["year"],data["period_end"][:7] if data["frequency"]=="quarter" else None)
            ob=_revenue_observation(data)
            if ob:comparisons.setdefault(key,[]).append(ob)
            if data.get("source_status")=="table_absent":continue
            if key not in result:
                result[key]={**data,**{k:dict(data[k]) for k in ("metric_sources","metric_basis","metric_counts","ranges")}}
                if "metric_status" in data:result[key]["metric_status"]=dict(data["metric_status"])
                result[key]["metric_dates"]={k:data["asof"] for k in data["metric_sources"]}
                continue
            target=result[key]
            if target["currency"]!=data["currency"]:continue
            if target.get("period_end") and data.get("period_end") and abs((date.fromisoformat(target["period_end"])-date.fromisoformat(data["period_end"])).days)>8:
                continue
            for field,source in data["metric_sources"].items():
                if field in target:continue
                target[field]=data[field]
                target["metric_sources"][field]=source
                target["metric_basis"][field]=data["metric_basis"][field]
                target["metric_dates"][field]=data["asof"]
                if target.get("metric_status"):target["metric_status"].pop(field,None)
                for attr in ("metric_counts","ranges"):
                    if field in data[attr]:target[attr][field]=data[attr][field]
            if not target.get("period_end"):target["period_end"]=data["period_end"]
    for key,obs in comparisons.items():
        if key in result:_compare_revenue(result[key],obs,reference)
    return sorted(result.values(),key=lambda r:(r["year"],r["frequency"],r["period_end"] or ""))


def name_terms(name):
    return set(re.findall(r"[a-z0-9]+",name.lower()))-{"inc","corp","corporation","company","common","stock","shares","class","plc","ltd","limited","holdings","group","the","co","sa"}


def suggest(text,ticker,name=""):
    found=[]
    words=name_terms(name)
    for group in re.findall(r'new Array\((("[^"]*"\s*,\s*){5}"[^"]*")\)',text):
        vals=re.findall(r'"([^"]*)"',group[0])
        slug,_,symbol=vals[-1].partition("|")
        if vals[1]!="Stocks" or symbol.split("|")[0]!=ticker or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,180}",slug):continue
        overlap=len(words.intersection(re.findall(r"[a-z0-9]+",vals[0].lower())))
        found.append((overlap,slug))
    if not found:return None
    score,slug=max(found,key=lambda r:r[0])
    return slug if score or not words else None


def _evidence(raw,ticker,asof,data=None,cik=None):
    if raw.get("ticker")!=ticker:return {}
    rows=raw.get("rows",[])
    saved=raw.get("sources",{})
    @lru_cache(maxsize=1)
    def reference():
        identifier=cik or raw.get("cik")
        listing=Path(data)/"universe.csv" if data else None
        if not identifier and listing and listing.is_file():identifier=_ciks(listing,listing.stat().st_mtime_ns).get(ticker)
        return _filing_reference(data,identifier,asof)
    def recent(series):
        return [r for r in series if isinstance(r.get("asof"),str) and
                (asof-timedelta(days=35)).isoformat()<=r["asof"]<=asof.isoformat() and re.fullmatch(r"\d{4}-\d{2}-\d{2}",r["asof"])]
    if raw.get("schema")!=SCHEMA:
        # Earlier snapshots did not verify the statement currency of the S&P table or the FactSet issuer name.
        verified=raw.get("sources",{})
        fact=[r for r in verified.get("factset",[]) if r.get("currency_basis")]
        rows=merge([recent(fact),recent([r for r in verified.get("spglobal",[]) if r.get("currency_basis")]),recent(verified.get("yahoo",[]))],reference)
    elif saved:
        rows=merge([recent(saved.get(k,[])) for k in ("factset","spglobal","yahoo")],reference)
    rows=_guard_reviewed_revenues(data,ticker,asof,rows)
    trusted=[]
    for r in rows:
        try:
            age=(asof-date.fromisoformat(r["asof"])).days
            url=urlsplit(r["source"])
            if url.scheme!="https" or not url.hostname or not 0<=age<=35:continue
            if not re.fullmatch("[A-Z]{3}",r["currency"]) or r["frequency"] not in {"annual","quarter"}:continue
            if not isinstance(r["year"],int) or not asof.year-1<=r["year"]<=2030:continue
            if r.get("period_end"):date.fromisoformat(r["period_end"])
            elif r["frequency"]=="quarter":continue
            if not r.get("metric_comparisons",{}).get("revenue") and not any(isinstance(r.get(k),(int,float)) and math.isfinite(r[k]) and r["metric_sources"].get(k)
                       for k in ("revenue","operating_income","net_income","net_income_common","eps","eps_gaap","bvps","equity")):continue
        except (KeyError,ValueError,TypeError):continue
        trusted.append(r)
    result={**raw,"rows":trusted}
    if rows and not trusted or raw.get("rows") and not rows:result["status"]="pending"
    result.update(retry.inspect(result))
    return result


def snapshot(data,ticker,cik=None,name=""):
    ticker=_ticker(ticker)
    raw=_read_json(Path(data)/"consensus"/(ticker+".json"))
    result=_evidence(raw,ticker,date.today(),data,cik) if _same_issuer(raw,cik,name) else {}
    if result.get("retry_sources"):result.update(retry.inspect(result,retry.gates(data)))
    return result


AUDIT_FIELDS="ticker cik name status checked annual_years quarter_ends revenue_years operating_income_years net_income_years eps_years book_years full_earnings_years sources revenue_comparison_years revenue_withheld_years first_pass_complete retry_sources retry_at".split()


@lru_cache(maxsize=4096)
def _availability(path,mtime,asof,cik,name):
    raw=_read_json(path) if mtime else {}
    item=_evidence(raw,path.stem,asof,path.parent.parent,cik) if _same_issuer(raw,cik,name) else {}
    rows=item.get("rows",[])
    annual=[r for r in rows if r["frequency"]=="annual"]
    def years(*keys):
        return " ".join(str(r["year"]) for r in annual if all(r.get(k) is not None for k in keys))
    return dict(status=item.get("status","pending"),checked=item.get("checked",""),annual_years=years(),
                first_pass_complete=bool(item.get("first_pass_complete")),provider_retries=item.get("provider_retries",{}),
                quarter_ends=" ".join(r["period_end"] for r in rows if r["frequency"]=="quarter"),
                revenue_years=years("revenue"),operating_income_years=years("operating_income"),net_income_years=years("net_income"),
                eps_years=" ".join(str(r["year"]) for r in annual if r.get("eps_gaap") is not None or r.get("eps") is not None),
                book_years=" ".join(str(r["year"]) for r in annual if r.get("bvps") is not None or r.get("equity") is not None),
                full_earnings_years=years("revenue","operating_income","net_income"),
                sources=" ".join(sorted({url for r in rows for url in r["metric_sources"].values()})),
                revenue_comparison_years=" ".join(str(r["year"]) for r in annual if r.get("metric_comparisons",{}).get("revenue")),
                revenue_withheld_years=" ".join(str(r["year"]) for r in annual if r.get("metric_comparisons",{}).get("revenue",{}).get("selection")=="withheld"))


def audit(data,roster):
    base=Path(data)/"consensus"
    versions={p.stem:p.stat().st_mtime_ns for p in base.glob("*.json")}
    today=date.today()
    holds=retry.gates(data)
    rows=[]
    for r in roster:
        item={**r,**_availability(base/(r["ticker"]+".json"),versions.get(r["ticker"],0),today,r.get("cik"),r["name"])}
        waits=item.pop("provider_retries")
        when=min((max(v["epoch"],holds.get(retry.HOSTS.get(k),(0,""))[0]) for k,v in waits.items()),default=0)
        rows.append({**item,"retry_sources":" ".join(sorted(waits)),"retry_at":retry.utc(when)})
    return rows


def due(raw,info=None):
    return raw.get("schema")!=SCHEMA or time.time()>=retry.next_attempt(raw,info or retry.inspect(raw))


_host_lock=threading.Lock()
_sp_request_lock=threading.Lock()
_next={}
_hold={}
def fetch(url):
    host=urlsplit(url).hostname
    if host==retry.HOSTS["spglobal"]:
        with _sp_request_lock:return _fetch(url,host)
    return _fetch(url,host)


def _fetch(url,host):
    data=retry.DATA_DIR.get()
    def check():
        persisted=retry.gates(data).get(host,(0,""))
        if persisted[0]>time.time():raise retry.ProviderWait(host,*persisted)
        remaining=_hold.get(host,0)-time.monotonic()
        if remaining>0:raise retry.ProviderWait(host,time.time()+remaining,"제공처 요청 제한")
    with _host_lock:
        now=time.monotonic()
        check()
        wait=max(now,_next.get(host,0))
        _next[host]=wait+.65
    if wait>now:time.sleep(wait-now)
    with _host_lock:
        check()
    headers={"User-Agent":"Mozilla/5.0"} if host=="finance.yahoo.com" else {}
    reply=requests.get(url,headers=headers,timeout=(5,13))
    header=reply.headers.get("Retry-After")
    if reply.status_code==429 or reply.status_code>=400 and header:
        from price_queue import retry_seconds
        now=time.time()
        seconds=retry_seconds(header,None,now)
        basis=f"HTTP {reply.status_code} · Retry-After {header}" if seconds is not None else f"HTTP {reply.status_code} · 1시간 기본 대기"
        if seconds is None:seconds=retry.FALLBACK_SECONDS
        with _host_lock:
            if data is None:_hold[host]=max(_hold.get(host,0),time.monotonic()+seconds)
            retry.embargo(data,host,now+seconds,basis)
        raise retry.ProviderWait(host,now+seconds,basis)
    reply.raise_for_status()
    return reply.content


def closing_cap(body,ticker,day,close):
    doc=html.fromstring(body)
    if not matched_title(doc,ticker):return None
    cur=doc.xpath("//text()[normalize-space(.)='USD']/../..")
    if not any("Nasdaq" in strings(n) for n in cur):return None
    field=doc.xpath("//*[@title='Market Cap (intraday)']/..")
    quote=doc.xpath("//*[@data-testid='qsp-price']")
    if len(field)!=1 or not quote:return None
    displayed=strings(field[0]).removeprefix("Market Cap (intraday)").strip()
    cap=number(displayed)
    price=number(strings(quote[0]))
    if not cap or cap<=0 or price is None or abs(price-close)>.0051:return None
    notices=quote[0].xpath("../../..//text()[contains(.,'At close:')]")
    stamp=date.fromisoformat(day)
    month_day=stamp.strftime("%B ")+str(stamp.day)
    if not any(re.search(r"At close:\s*"+month_day+r"(?:,\s*"+str(stamp.year)+r")?\s+at\b",n) for n in notices):return None
    if not 0<=(date.today()-stamp).days<=7:return None
    precision=re.fullmatch(r"(?:\d[\d,]*)(?:\.(\d+))?\s*([KMBT]?)",displayed,re.I)
    rounding=10**(-len(precision[1] or ""))*{"":1,"K":1e3,"M":1e6,"B":1e9,"T":1e12}[precision[2].upper()] if precision else None
    return dict(ticker=ticker,date=day,currency="USD",price=price,value=cap,rounding_step=rounding,checked_epoch=time.time(),
                source="https://finance.yahoo.com/quote/"+ticker+"/",basis="Yahoo Finance 게시 시가총액 · 종가·거래일 대조 · 반올림 공시값")


def refresh_cap(ticker,data):
    from market_data import load_prices
    p=load_prices(ticker,data)
    if not p.get("history"):return
    last=p["history"][-1]
    file=Path(data)/"prices"/(ticker+"-capitalization.json")
    if _read_json(file).get("date")==last["date"]:return
    ctx=retry.DATA_DIR.set(data)
    try:raw=fetch("https://finance.yahoo.com/quote/"+ticker+"/")
    finally:retry.DATA_DIR.reset(ctx)
    r=closing_cap(raw,ticker,last["date"],last["close"])
    if r:_write_json(file,r)


def collect(ticker,name,data,fast=False):
    folder=Path(data)/"consensus"
    path=folder/(_ticker(ticker)+".json")
    old=_read_json(path)
    listing=Path(data)/"universe.csv"
    cik=_ciks(listing,listing.stat().st_mtime_ns).get(ticker) if listing.is_file() else None
    if not _same_issuer(old,cik,name):old={}
    if old.get("rows") and old.get("checked") and old["checked"]!=date.today().isoformat():
        archive=folder/"asof"/ticker/(date.fromisoformat(old["checked"]).isoformat()+".json")
        if not archive.exists():_write_json(archive,old)
    sources={};removed=set()
    provider_states=retry.states(old) if old.get("schema")==SCHEMA else {}
    retrying=any(s.get("status") in {"retry","error"} for s in provider_states.values())
    failures={k:v for k,v in old.get("errors",{}).items() if provider_states.get(k,{}).get("status") in {"retry","error"}}
    today=date.today().isoformat()
    def read(key,fn):
        prev=provider_states.get(key,{})
        if retrying and prev.get("status") in {"ready","no_coverage"} and prev.get("checked")==today:return
        if retrying and prev.get("status")=="error" and old.get("status")!="error" and time.time()-prev.get("checked_epoch",0)<3600:return
        host=retry.HOSTS[key]
        hold=retry.gates(data).get(host,(0,""))
        if prev.get("status")=="retry" and prev.get("retry_epoch",0)>hold[0]:
            hold=(prev["retry_epoch"],prev.get("basis","제공처 요청 제한"))
        ctx=retry.DATA_DIR.set(data)
        stamp=dict(checked=today,checked_epoch=time.time())
        try:
            if hold[0]>time.time():raise retry.ProviderWait(host,*hold)
            sources[key]=fn()
        except retry.ProviderWait as exc:
            provider_states[key]=dict(**stamp,status="retry",retry_epoch=exc.until,basis=exc.basis)
            failures[key]=str(exc)
            return
        except requests.HTTPError as exc:
            if exc.response.status_code in {404,410}:sources[key]=[];removed.add(key)
            else:
                provider_states[key]=dict(**stamp,status="error")
                failures[key]=str(exc)[:220]
                return
        except (requests.RequestException,ValueError,OSError,IndexError,KeyError) as exc:
            provider_states[key]=dict(**stamp,status="error")
            failures[key]=str(exc)[:220]
            return
        finally:retry.DATA_DIR.reset(ctx)
        failures.pop(key,None)
        provider_states[key]=dict(**stamp,status="ready" if sources[key] else "no_coverage")
    def mi():
        slug=old.get("slug") if old.get("schema",0)>=2 and old.get("company_name")==name else None
        if not slug:
            candidate=ticker.lower()
            url=BI+"/stocks/"+candidate+"-stock"
            try:body=fetch(url)
            except requests.HTTPError as exc:
                if exc.response.status_code not in {404,410}:raise
                body=None
            if body:
                doc=html.fromstring(body)
                issuer=" ".join(doc.xpath("//h1//text()|//title[1]/text()"))
                if matched_title(doc,ticker) and name_terms(name) & name_terms(issuer):
                    canonical=next(iter(doc.xpath("//link[@rel='canonical']/@href")),"")
                    parsed=re.fullmatch(re.escape(BI)+r"/stocks/([a-zA-Z0-9_.-]{1,180})-stock/?",canonical)
                    old["slug"]=parsed[1] if parsed else candidate
                    return factset(body,ticker,canonical if parsed else url)
            slug=suggest(fetch(BI+"/ajax/SearchController_Suggest?query="+ticker).decode(),ticker,name)
        if not slug:return []
        url=BI+"/stocks/"+slug+"-stock"
        rows=factset(fetch(url),ticker,url)
        if rows:old["slug"]=slug
        return rows
    saved=dict(old.get("sources",{})) if old.get("schema",0)>=2 and old.get("company_name")==name else {}
    migrating=old.get("schema")==2 and old.get("company_name")==name and time.time()-old.get("checked_epoch",0)<86400
    if old.get("schema")!=SCHEMA:saved["factset"]=[r for r in saved.get("factset",[]) if r.get("currency_basis")]
    if not migrating or old.get("sources",{}).get("factset") or old.get("errors",{}).get("factset"):
        read("factset",mi)
    factset_rows=sources.get("factset",saved.get("factset",[]) if retrying else [])
    sp_outstanding=provider_states.get("spglobal",{}).get("status") in {"retry","error"}
    if (sp_outstanding or not factset_rows or any(r.get("revenue")==0 for r in factset_rows)) and (not migrating or "spglobal" not in saved and not old.get("sources",{}).get("factset")):
        url="https://stockanalysis.com/stocks/"+ticker.lower()+"/forecast/"
        read("spglobal",lambda:spglobal(fetch(url),ticker,url,data))
    if (not fast or not any(sources.values())) and (not migrating or "yahoo" not in saved):
        url="https://finance.yahoo.com/quote/"+ticker+"/analysis/"
        read("yahoo",lambda:yahoo(fetch(url),ticker,url))
    for key,rows in sources.items():
        if key=="yahoo" and not rows and key not in removed and saved.get(key):
            saved[key]=[dict(r,source_status="table_absent",source_status_note=YAHOO_ABSENT_NOTE) for r in saved[key]]
        else:saved[key]=rows
    # Keep last known estimates through transport failures with their original observation date.
    for key,rows in list(saved.items()):
        saved[key]=[r for r in rows if (date.today()-date.fromisoformat(r["asof"])).days<=35]
    merged=_guard_reviewed_revenues(data,ticker,date.today(),merge([saved.get(key,[]) for key in ("factset","spglobal","yahoo")]))
    result=dict(schema=SCHEMA,ticker=ticker,cik=cik,company_name=name,checked=date.today().isoformat(),checked_epoch=time.time(),status="ready" if merged else "error" if failures else "no_coverage",
                rows=merged,sources=saved,errors=failures,provider_states=provider_states,slug=old.get("slug"))
    result.update(retry.inspect(result))
    _write_json(path,result)
    return result


def report_snapshot(data,ticker,close):
    base=Path(data)/"consensus"
    ticker=_ticker(ticker)
    paths=[base/(ticker+".json"),*sorted((base/"asof"/ticker).glob("*.json"),reverse=True)]
    for path in paths:
        snapshot=_read_json(path)
        if (snapshot.get("ticker")==ticker and 0<snapshot.get("checked_epoch",0)<=close.timestamp()
                and (close.timestamp()-snapshot["checked_epoch"])/86400<=35):
            listing=Path(data)/"universe.csv"
            cik=_ciks(listing,listing.stat().st_mtime_ns).get(ticker) if listing.is_file() else None
            if not _same_issuer(snapshot,cik):continue
            rows=[r for r in _evidence(snapshot,ticker,close.date(),data,cik)["rows"] if r["frequency"]=="annual" and close.year<=r["year"]<=2030]
            if not listing.is_file():return rows
            from forecast import _annual,_labels,_market,_records,_valuation
            from fiscal_periods import headers,identify
            if not rows:return []
            day=close.date().isoformat()
            financials,records,currency=_records(cik,data,None,(close.date()-timedelta(days=1)).isoformat())
            filed=[h for h in headers(cik,data) if h["filed"]<day]
            actuals=_annual(records,currency,_labels(cik,data),[],filed,cik)
            market=_market(ticker,cik,data,financials,currency,as_of=day)
            reports=[]
            for r in rows:
                result=_valuation(r,market,True)
                identify(result,actuals,[])
                if actuals and r.get("period_end") and r["period_end"]<=actuals[-1]["date"]:continue
                reports.append(result)
            return reports
    return []


class ConsensusQueue:
    def __init__(self,data):
        self.data=Path(data)
        self.stop=threading.Event()
        self.condition=threading.Condition()
        self.urgent=deque()
        self.bulk=deque()
        self.running=set()
        self.forced=set()
        self.deferred={}
        self.retry_running=False
        self.threads=[]

    def request(self,ticker,name="",force=False,cik=None):
        item=_read_json(self.data/"consensus"/(_ticker(ticker)+".json"))
        mismatch=not _same_issuer(item,cik,name)
        if mismatch:item={}
        info=retry.inspect(item,retry.gates(self.data))
        with self.condition:
            if ticker in self.running or any(s==ticker for s,_ in self.urgent):return {"state":"loading"}
            if mismatch or force and not info["retry_sources"] and time.time()-item.get("checked_epoch",0)>=30:self.forced.add(ticker)
            if not due(item,info) and ticker not in self.forced:
                if info["retry_sources"]:
                    self.deferred[ticker]=(retry.next_attempt(item,info),name)
                    self.condition.notify_all()
                return {"state":info["status"],"retry_at":info["retry_at"],"retry_sources":info["retry_sources"]}
            self.urgent.append((ticker,name))
            self.condition.notify_all()
        return {"state":"pending"}

    def start(self,roster):
        self.roster=roster
        self.scan()
        for i in range(8):
            t=threading.Thread(target=self.work,daemon=True,name="analyst-consensus")
            t.start()
            self.threads.append(t)

    def scan(self):
        known={p.stem for p in (self.data/"consensus").glob("*.json")}
        rows=sorted(self.roster(),key=lambda r:(r["ticker"] in known,PRIORITY.index(r["ticker"]) if r["ticker"] in PRIORITY else 999))
        with self.condition:
            queued={t for t,_ in self.bulk}|{t for t,_ in self.urgent}|self.running
            self.bulk.extend((r["ticker"],r["name"]) for r in rows if r["ticker"] not in queued)
            self.last_scan=time.monotonic()
            self.condition.notify_all()

    def work(self):
        while not self.stop.is_set():
            with self.condition:
                if not self.urgent and not self.bulk:
                    if time.monotonic()-self.last_scan>3600:
                        self.scan()
                        continue
                    earliest=min(self.deferred,key=lambda t:self.deferred[t][0],default=None) if not self.retry_running else None
                    left=self.deferred[earliest][0]-time.time() if earliest else 30
                    if not earliest or left>0:
                        self.condition.wait(min(30,left))
                        continue
                    _,name=self.deferred.pop(earliest)
                    self.bulk.append((earliest,name))
                ticker,name=(self.urgent or self.bulk).popleft()
                if ticker in self.running:continue
                self.running.add(ticker)
                self.deferred.pop(ticker,None)
                force=ticker in self.forced
                self.forced.discard(ticker)
            owns_retry=False
            try:
                existing=_read_json(self.data/"consensus"/(ticker+".json"))
                if not _same_issuer(existing,None,name):existing={}
                info=retry.inspect(existing,retry.gates(self.data))
                if force or due(existing,info):
                    if info["retry_sources"]:
                        with self.condition:
                            if self.retry_running:
                                self.deferred[ticker]=(time.time()+5,name)
                                continue
                            self.retry_running=owns_retry=True
                    existing=collect(ticker,name,self.data)
                    info=retry.inspect(existing,retry.gates(self.data))
                if info["retry_sources"]:
                    with self.condition:self.deferred[ticker]=(retry.next_attempt(existing,info),name)
            except Exception:
                LOG.exception("Consensus %s",ticker)
            finally:
                with self.condition:
                    self.running.discard(ticker)
                    if owns_retry:self.retry_running=False
                    self.condition.notify_all()

    def close(self):
        self.stop.set()
        with self.condition:self.condition.notify_all()
