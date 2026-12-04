"""ASML's quarterly US GAAP exhibits and statutory ordinary-share disclosures."""
import re
from datetime import date, datetime, timedelta
from urllib.parse import urljoin

from bs4 import BeautifulSoup


CAPTIONS = {
    "Total net sales": "revenue", "Income from operations": "operating_income",
    "Net income": "income", "Income before income taxes": "pretax",
    "Benefit from (provision for) income taxes": "tax", "Provision for income taxes": "tax",
    "Income tax expense": "tax", "Income after income taxes": "after_tax_continuing",
    "Cash and cash equivalents": "cash", "Long-term debt": "lt_debt",
    "Total assets": "assets", "Total liabilities": "liabilities", "Total shareholders' equity": "equity",
}
FLOW = {"revenue","operating_income","income","pretax","tax","after_tax_continuing"}
AMOUNT = r"(?:\(?-?\d[\d,]*\.\d+\)?|—)"
MONTH_DAY = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2}"


def _normalized(text):
    return " ".join(text.replace("’","'").replace("‘","'").split()).replace(" )",")")


def _quarter_columns(block,captions=CAPTIONS):
    # The summary also includes YTD comparisons. Only the separate five-quarter
    # schedule has five consecutive quarter-end dates and five corresponding years.
    dates=re.search(rf"((?:{MONTH_DAY},\s*){{5}})",block)
    years=re.search(r"\b((?:20\d\d\s+){4}20\d\d)\b",block)
    if not dates or not years or "in millions" not in block.lower():
        return (),{}
    days=re.findall(MONTH_DAY,dates.group(1))
    years=years.group(1).split()
    ends=[date(int(year),datetime.strptime(day.split()[0][:3],"%b").month,int(day.split()[1]))
          for day,year in zip(days,years)]
    if not all(65 <= (b-a).days <= 110 for a,b in zip(ends,ends[1:])):
        return (),{}
    values={}
    for label,metric in captions.items():
        match=re.search(rf"(?<!\w){re.escape(label)}\s+((?:{AMOUNT}\s+){{4}}{AMOUNT})(?=\s|$)",block,re.I)
        if match:
            numbers=[0 if x=="—" else round(float(x.replace(",","").replace("(","-").replace(")",""))*1_000_000)
                     for x in match.group(1).split()]
            values[metric]=[-x for x in numbers] if label.startswith(("Benefit from","Provision for")) else numbers
    return ends,values


def shareholder_statements(content,filed,url):
    """ASML's consolidated US-GAAP five-quarter cash flows are reported in EUR millions."""
    soup=BeautifulSoup(content,"lxml")
    for sup in soup.find_all("sup"):sup.decompose()
    document=_normalized(soup.get_text(" ",strip=True))
    if "ASML" not in document or "US GAAP" not in document or not ("EUR" in document or "€" in document):
        return []
    captions={"Dividend paid":"cash_div_common","Dividends paid":"cash_div_common","Purchase of shares":"cash_buybacks",
              "Purchase of treasury shares":"cash_buybacks","Net proceeds from issuance of shares":"cash_issuance",
              "Net income":"cash_income"}
    tables=soup.find_all("table")
    blocks=[t.get_text(" ",strip=True) for t in tables] if tables else [str(n) for n in soup.find_all(string=True)
             if "Dividend paid" in n or "Total net sales" in n or "Cash flows from financing" in n]
    rows={}
    for text in blocks:
        ends,fields=_quarter_columns(_normalized(text),captions)
        if not ends or not 0<(date.fromisoformat(filed)-ends[-1]).days<=100:continue
        for i,end in enumerate(ends[1:],1):
            for metric,values in fields.items():
                v=values[i]
                if metric in {"cash_div_common","cash_buybacks"}:
                    if v>0:continue
                    v=-v
                r=dict(metric=metric,start=(ends[i-1]+timedelta(days=1)).isoformat(),end=end.isoformat(),filed=filed,
                       currency="EUR",value=v,priority=0,source=url)
                rows[metric,end]=r
                if metric=="cash_div_common":rows["cash_div_all",end]=dict(r,metric="cash_div_all")
    return list(rows.values())


def statements(content,filed,url):
    """Read a five-quarter schedule, excluding unidentifiable or unreconciled rows."""
    soup=BeautifulSoup(content,"lxml")
    for sup in soup.find_all("sup"):
        sup.decompose()
    document=_normalized(soup.get_text(" ",strip=True))
    if "ASML" not in document or "US GAAP" not in document or not ("EUR" in document or "€" in document):
        return []
    tables=soup.find_all("table")
    # Later exhibits encode each PDF slide's transcription as a single text node.
    blocks=[t.get_text(" ",strip=True) for t in tables] if tables else [
        str(n) for n in soup.find_all(string=True) if "Total net sales" in n or "Total assets" in n]
    schedules={}
    for text in blocks:
        ends,values=_quarter_columns(_normalized(text))
        if ends and values:
            schedules.setdefault(tuple(ends),{}).update(values)
    rows=[]
    for ends,fields in schedules.items():
        if ends[-1].isoformat()>=filed or (date.fromisoformat(filed)-ends[-1]).days>100:
            continue
        for i,end in enumerate(ends):
            if all(k in fields for k in ("assets","liabilities","equity")):
                tied=abs(fields["assets"][i]-fields["liabilities"][i]-fields["equity"][i])<=200_000
            else:
                tied=False
            for metric,values in fields.items():
                if metric in ("assets","liabilities") or (metric=="equity" and not tied) or (metric in FLOW and i==0):
                    continue
                if metric=="tax" and "after_tax_continuing" in fields and "pretax" in fields:
                    if abs(fields["pretax"][i]-values[i]-fields["after_tax_continuing"][i])>200_000:
                        continue
                start=(ends[i-1]+timedelta(days=1)).isoformat() if metric in FLOW else ""
                rows.append(dict(metric=metric,start=start,end=end.isoformat(),filed=filed,value=values[i],
                                 currency="EUR",source=url,priority=20))
    return rows


def statutory_shares(content,filed,url):
    soup=BeautifulSoup(content,"lxml")
    txt=_normalized(soup.get_text(" ",strip=True))
    if "ASML" not in txt or not re.search(r"STATUTORY INTERIM REPORT",txt,re.I):
        return []
    full=r"((?:June|July) \d{1,2}, 20\d{2})"
    exact=re.findall(rf"As of {full}, the number of issued shares was [\d,]+\. This includes the number of issued and outstanding shares of ([\d,]+)",txt,re.I)
    rounded=re.findall(rf"Balance at {full} \(unaudited\) (\d{{3}}\.\d) ",txt,re.I)
    kind="shares" if exact else "shares_rounded_100k"
    if not exact and not re.search(r"Issued and Outstanding Shares",txt,re.I):
        return []
    result=[]
    for sample,amount in exact or rounded:
        end=datetime.strptime(sample,"%B %d, %Y").date()
        if 0 < (date.fromisoformat(filed)-end).days < 60:
            value=round(float(amount.replace(",",""))*(1 if exact else 1_000_000))
            result.append(dict(metric=kind,start="",end=end.isoformat(),filed=filed,value=value,
                               currency="shares",source=url,priority=20))
    return result


def refresh(filings,folder,get,read,write,fields):
    existing=read(folder/"supplemental_facts.csv")
    latest=max((r["filed"] for r in existing if r["metric"]=="revenue"),default="")
    recent=[f for f in filings if f["form"]=="6-K" and f["date"]>latest and
            re.search(r"quarterlyfilings|q[1-4]results",f["url"],re.I)]
    additions=[];cash=[]
    for f in sorted(recent,key=lambda r:r["date"]):
        root=f["url"].rsplit("/",1)[0]+"/"
        index=BeautifulSoup(get(root+f["accession"]+"-index.htm"),"lxml")
        for tr in index.find_all("tr"):
            cells=tr.find_all("td",recursive=False)
            if len(cells)<4 or cells[3].get_text(strip=True) not in {"EX-99.3","EX-99.4"}:
                continue
            link=cells[2].find("a",href=True)
            if not link:
                continue
            url=urljoin(root,link["href"])
            if not url.startswith(root) or not url.endswith((".htm",".html")):
                continue
            parse=statements if cells[3].get_text(strip=True)=="EX-99.3" else statutory_shares
            body=get(url)
            additions+=parse(body,f["date"],url)
            if parse is statements:cash+=shareholder_statements(body,f["date"],url)
    if additions:
        write(folder/"supplemental_facts.csv",fields,existing+additions)
    if cash:
        write(folder/"shareholder_supplement.csv",fields,read(folder/"shareholder_supplement.csv")+cash)
