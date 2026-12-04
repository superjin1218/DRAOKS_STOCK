"""Reconcile standardized Companyfacts concepts against the filed income statement."""
import csv
import io
import json
import re
import zipfile
from functools import lru_cache
from pathlib import Path


SALES=("RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet","Revenue",
       "RevenueFromContractWithCustomerIncludingAssessedTax")
BANK=("InterestIncomeExpenseNet","NoninterestIncome")
BANK_NET=("InterestIncomeExpenseNet","InterestRevenueExpenseNet","InterestIncomeOther","NetInvestmentIncome","NetInterestIncome")
BANK_OTHER=("NoninterestIncome","NoninterestIncomeExpenseNet","NoninterestIncomeOtherOperatingIncome","OperatingIncomeLoss",
            "RevenueNotFromContractWithCustomerExcludingInterestIncome","RevenueFromContractWithCustomerIncludingAssessedTax",
            "RevenueFromContractWithCustomerExcludingAssessedTax","OtherServiceChargesCommissionsAndFees")
BANK_SICS={"6021","6022","6029","6035","6036","6712"}
TOTAL=re.compile(r"^(?:total |consolidated )?(?:(?:net |operating |consolidated )?(?:revenues?|sales)(?: and (?:merchandising )?revenues?)?)(?: net| from operations| from continuing operations| from contracts with customers)?$")
PRIORITY=-20


def face_rule(lines,bank):
    labels={tag:re.sub(r"[^a-z0-9]+"," ",label.lower()).strip() for tag,label in lines if label}
    if bank:
        if all(k in labels for k in BANK):return BANK
        net=next((k for k in BANK_NET if k in labels and (k==BANK[0] or re.fullmatch(
            r"(?:total )?net interest (?:and dividend )?income",labels[k]))),None)
        other=next((k for k in BANK_OTHER if k in labels and (k==BANK[1] or re.fullmatch(
            r"total non ?interest (?:income|revenues?)(?: net)?",labels[k]))),None)
        if net and other:return net,other
    available=[k for k in SALES if k in labels and TOTAL.fullmatch(labels[k])]
    explicit=[k for k in available if labels[k].startswith(("total ","consolidated "))]
    if len(explicit)==1:return tuple(explicit)
    if len(available)==1:return tuple(available)
    return ()


@lru_cache(maxsize=3)
def _index(path,version):
    with zipfile.ZipFile(path) as z:return json.loads(z.read("manifest.json"))


def manifest(data):
    path=Path(data)/"statement_revenue.zip"
    return _index(path,path.stat().st_mtime_ns) if path.is_file() else {}


@lru_cache(maxsize=40)
def _archived(path,version,cik):
    from financial_snapshot import reference_archive
    with reference_archive(path) as z:
        with z.open(cik+"/revenue.csv") as f:return list(csv.DictReader(io.TextIOWrapper(f,encoding="utf8")))


def observations(data,cik):
    path=Path(data)/"statement_revenue.zip"
    key=str(cik or "").lstrip("0")
    saved=_archived(path,path.stat().st_mtime_ns,key) if key in manifest(data).get("corrected",{}) else []
    from market_data import _csv
    return saved+_csv(Path(data)/key/"statement_revenue.csv")+_csv(Path(data)/key/"bank_statement.csv") if key else []


def live_observations(payload,cik,data):
    config=manifest(data).get("rules",{}).get(str(cik).lstrip("0"))
    if not config:return []
    tags=config["tags"]
    by_period={}
    for tag in tags:
        concept=next((ns[tag] for ns in payload.get("facts",{}).values() if tag in ns),{})
        for currency,rows in concept.get("units",{}).items():
            if not re.fullmatch("[A-Z]{3}",currency):continue
            for r in rows:
                if r.get("form","").removesuffix("/A") not in {"10-Q","10-K","20-F","40-F","6-K"}:continue
                if not r.get("start") or r["filed"]<config["filed"] or r["end"]>r["filed"]:continue
                if r["filed"]==config["filed"] and r["accn"]!=config.get("accession"):continue
                by_period.setdefault((r["accn"],r["start"],r["end"],r["filed"],currency),{})[tag]=r["val"]
    out=[]
    for (acc,start,end,filed,unit),values in by_period.items():
        if all(t in values for t in tags):
            source=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{acc}-index.htm"
            out.append(dict(metric="revenue",start=start,end=end,filed=filed,currency=unit,
                            value=sum(values[t] for t in tags),priority=PRIORITY+1,source=source))
    return out


def inline_bank_rows(content,cik,filing,tags):
    """Read a confirmed bank's company-specific line from its own filed iXBRL."""
    from lxml import html
    root=html.fromstring(content,parser=html.HTMLParser(huge_tree=True,recover=True))
    contexts={};units={};pairs={}
    def name(node):
        return node.tag.lower().split(":")[-1] if isinstance(node.tag,str) else ""
    for n in root.iter():
        if name(n)=="context":
            parts={name(x):"".join(x.itertext()).strip() for x in n.iterdescendants()}
            if any(k in parts for k in ("explicitmember","typedmember","segment","scenario")):continue
            if parts.get("startdate") and parts.get("enddate"):contexts[n.get("id")]=(parts["startdate"],parts["enddate"])
        elif name(n)=="unit":
            parts=[x for x in n.iterdescendants() if name(x)=="measure"]
            if len(parts)==1:
                unit="".join(parts[0].itertext()).split(":")[-1].strip()
                if re.fullmatch("[A-Z]{3}",unit):units[n.get("id")]=unit
    for n in root.iter():
        if name(n)!="nonfraction":continue
        tag=(n.get("name") or "").split(":")[-1]
        if tag not in tags or n.get("contextref") not in contexts or n.get("unitref") not in units:continue
        tr=next((r for r in n.iterancestors() if name(r)=="tr"),None)
        if tr is None:continue
        # Captions precede numeric cells. A note that happens to use the same
        # extension tag must not redefine the statement subtotal.
        text=" ".join(" ".join(tr.itertext()).split())
        label=re.split(r"(?:\s+\$|\s+[(−-]?\d)",text,maxsplit=1)[0].strip(" :$\xa0")
        required_net=tag in BANK_NET and re.fullmatch(r"(?:total )?net interest (?:and dividend )?income",label,re.I)
        required_other=tag in BANK_OTHER and re.fullmatch(r"(?:total )?non[\s-]?interest (?:income|revenues?)(?:,? net)?",label,re.I)
        if not required_net and not required_other:continue
        raw="".join(n.itertext()).strip().replace(",","").replace("$","").strip()
        try:
            val=0 if raw in {"—","–","-"} else float(raw.strip("()"))
            val*=10**int(n.get("scale","0"))
        except (ValueError,OverflowError):continue
        if n.get("sign")=="-":val=-val
        s,e=contexts[n.get("contextref")]
        if e<=filing["filed"]:
            pairs.setdefault((s,e,units[n.get("unitref")]),{}).setdefault(tag,set()).add(val)
    rows=[]
    for (s,e,currency),values in pairs.items():
        if all(len(values.get(t,()))==1 for t in tags):
            rows.append(dict(metric="revenue",start=s,end=e,filed=filing["filed"],currency=currency,
                value=sum(next(iter(values[t])) for t in tags),priority=PRIORITY-1,source=filing["url"]))
    return rows
