"""Public-source bank quarters and crop balance-sheet vintages."""
import io
import re
from datetime import date
from urllib.parse import urljoin

import openpyxl
import xlrd
from bs4 import BeautifulSoup

from indicators import observation


def fdic(get, month_end):
    base="https://www.fdic.gov/quarterly-banking-profile"
    index=BeautifulSoup(get(base).content,"html.parser")
    quarter=next(a["href"] for a in index.select("a[href]") if re.search("quarterly-banking-profile-(?:q[1-4]|[1-4]q)-20",a["href"]))
    page=BeautifulSoup(get(urljoin(base,quarter)).content,"html.parser")
    url=urljoin(base,next(a["href"] for a in page.select("a[href]") if "time-series-spreadsheet" in a["href"] and a["href"].endswith(".xlsx")))
    book=openpyxl.load_workbook(io.BytesIO(get(url).content),data_only=True,read_only=True)
    try:
        rows=list(book["Ratios by Asset Size Groups"].values)
        saldo=list(book["Balance Sheet"].values)
        headings=next(r for r in saldo if any(re.fullmatch(r"\d{4}Q[1-4]",str(x)) for x in r))
        values={"deposits":next(r for r in saldo if str(r[1]).strip()=="Deposits")}
        for key,heading in (("fdic","Percent of Loans and Leases Noncurrent"),("chargeoff","Quarterly Annualized Net Charge-Off Rate")):
            start=next(i for i,r in enumerate(rows) if r[1]==heading)
            block=rows[start:start+14]
            matched=next(r for r in block if r[1]=="All Insured Institutions")
            if next(r for r in block if r[1]=="Asset Size Group")[2:]!=headings[2:]:
                raise ValueError("FDIC quarter headers do not match")
            values[key]=matched
        for i,col in enumerate(headings):
            match=re.fullmatch(r"(\d{4})Q([1-4])",str(col))
            if match and int(match[1])>=date.today().year-11:
                for key,row in values.items():
                    yield observation(key,month_end(int(match[1]),int(match[2])*3),row[i],url=url,basis="FDIC 보험가입 전체 기관 · 분기 공표")
    finally:
        book.close()


def crop_balance(get,month_shift,month_end):
    for offset in range(-11,1):
        monthly=month_shift(date.today(),offset)
        url="https://www.usda.gov/oce/commodity/wasde/wasde"+monthly.strftime("%m%y")+".xls"
        try:
            raw=get(url).content
        except Exception:
            continue
        if not raw.startswith(b"\xd0\xcf"):
            continue
        book=xlrd.open_workbook(file_contents=raw)
        targets={"U.S. Wheat Supply and Use":("wheatstocks",""),
                 "U.S. Feed Grain and Corn Supply and Use":("cornstocks","CORN"),
                 "U.S. Soybeans and Products Supply and Use (Domestic Measure)":("soystocks","SOYBEANS")}
        for sheet in book.sheets():
            if sheet.nrows<12 or sheet.ncols<4:
                continue
            if str(sheet.cell_value(0,0)).strip()!=monthly.strftime("%B %Y"):
                continue
            title=str(sheet.cell_value(4,0)).strip()
            key=next((v for k,v in targets.items() if title.startswith(k)),None)
            if key is None:
                continue
            sec,section=key
            start=next((n for n in range(sheet.nrows) if str(sheet.cell_value(n,0)).strip()==section),None) if section else 0
            if start is None: continue
            row=next((sheet.row_values(i) for i in range(start,sheet.nrows) if str(sheet.cell_value(i,0)).strip().lower()=="ending stocks"),None)
            if not row: continue
            proj={i:str(v) for i,v in enumerate(sheet.row_values(8)) if "Proj" in str(v)}
            if not proj: continue
            i=max(proj)
            # A month-end stamp identifies the report vintage, not a daily publication timestamp.
            yield observation(sec,month_end(monthly.year,monthly.month),row[i],marketing_year=proj[i],
                              basis="WASDE 발표월 · 미국 마케팅연도 기말재고 전망 · 백만 부셸",url=url)
