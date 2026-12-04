"""Verify SEC FSDS PRE/NUM/SUB snapshots and reconcile borrowing captions on the filed balance sheet.

Input names are fsd-{num,pre,sub}-YYYYqN.parquet and fsd-{num,pre,sub}.json (the
Hugging Face tree with LFS hashes from syncster-data/economic-data/sec/financial_statements).
"""
import csv
import hashlib
import io
import itertools
import json
import os
import re
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "https://www.sec.gov/dera/data/financial-statement-data-sets.html"
MIRROR = "https://huggingface.co/datasets/syncster-data/economic-data/tree/main/sec/financial_statements"
FIELDS = "period filed metric value currency cash equity total_equity source captions".split()
DEBT = re.compile(r"\b(?:debt|borrowings?|loans? payable|notes? payable|bonds? payable|credit facilities|credit facility|"
                  r"line[s]? of credit|commercial paper|senior notes|convertible notes|promissory notes|"
                  r"finance lease(?:s| obligations?| liabilities)?|capital lease(?:s| obligations?| liabilities)?|"
                  r"financing obligations?|secured borrowings?|repurchase agreements?)\b",re.I)
EXCLUDED = re.compile(r"debt (?:issuance|discount|securit|derivative)|deferred (?:tax|financing)|"
                      r"interest payable|operating lease|pension|debt extinguishment",re.I)


def balance(entries):
    # entries are ordered PRE captions with undimensioned, same-accession NUM amounts.
    values = {tag:val for tag,_,val in entries}
    positions = {tag:i for i,(tag,_,_) in enumerate(entries)}
    assets, current = positions.get("Assets"), positions.get("LiabilitiesCurrent")
    if assets is None or current is None or assets>=current:
        return None
    total = positions.get("Liabilities")
    if total is not None:
        total_liab = values["Liabilities"]
    elif "LiabilitiesNoncurrent" in positions:
        total = positions["LiabilitiesNoncurrent"]
        total_liab = values["LiabilitiesCurrent"] + values["LiabilitiesNoncurrent"]
    else:
        # Some primary statements give no liabilities subtotal. Prove it from
        # assets less total equity, rejecting any unresolved mezzanine balances.
        equity = values.get("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",values.get("StockholdersEquity"))
        if equity is None:
            return None
        total_liab = values["Assets"] - equity
        total = next((i for i,(tag,_,_) in enumerate(entries) if i>current and tag in {
            "PreferredStockValue","PreferredStockValueOutstanding","CommonStockValue","CommonStocksIncludingAdditionalPaidInCapital",
            "AdditionalPaidInCapital","AdditionalPaidInCapitalCommonStock","StockholdersEquity"}),None)
    if total is None or total<=current:
        return None
    sections = (entries[assets+1:current],entries[current+1:total])
    totals = (values["LiabilitiesCurrent"], total_liab-values["LiabilitiesCurrent"])
    # EDGAR normalizes displayed millions/thousands to currency units. A rounded
    # sum may differ by one displayed unit, capped at 0.01% of the reported subtotal.
    granularity = next((unit for unit in (1e6,1e5,1e4,1e3,100,10)
                        if all(value % unit == 0 for _,_,value in entries)),1.0)
    found = []
    for section, expected in zip(sections,totals):
        items = [(t,l,v) for t,l,v in section if t!="LiabilitiesNoncurrent"]
        tolerance = max(0.01,min(granularity,abs(expected)*.0001))
        if len({t for t,_,_ in items}) != len(items) or abs(sum(v for _,_,v in items)-expected) > tolerance:
            return None
        borrowings = []
        for tag, label, val in items:
            if EXCLUDED.search(label):
                continue
            if DEBT.search(label):
                if val<0:
                    return None
                borrowings.append((tag,label,val))
            elif re.search(r"loan|borrow|financ|mortgage|lend|convertible|debenture|note payable|credit facilit|guaranteed note",label,re.I):
                # Unresolved financing captions invalidate this basis for the quarter.
                return None
        found.append(borrowings)
    debt = found[0]+found[1]
    if not debt:
        return None
    metric = "statement_borrowings"
    if not found[0] and any(t in {"LongTermDebtNoncurrent","LongTermDebtAndCapitalLeaseObligations"}
                            or re.search(r"excluding current|net of current|less current",l,re.I) for t,l,_ in found[1]):
        metric = "statement_borrowings_no_current_caption"
    return dict(metric=metric,value=sum(v for _,_,v in debt),
                cash=values.get("CashAndCashEquivalentsAtCarryingValue",""),equity=values.get("StockholdersEquity",""),
                total_equity=values.get("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",""),
                captions=" | ".join(f"{l}={v:.2f}" for _,l,v in debt))


def iso(day):
    return f"{day[:4]}-{day[4:6]}-{day[6:]}"


def build(folder,target):
    import duckdb
    db = duckdb.connect()
    db.execute("SET threads=3")
    db.read_csv(str(ROOT/"data/universe.csv"),all_varchar=True).create_view("securities")
    meta = {t:{Path(x["path"]).name:x for x in json.loads((folder/f"fsd-{t}.json").read_bytes())}
            for t in ("pre","num","sub")}
    all_proofs = defaultdict(dict)
    digests = {}
    for quarter in sorted(q for q in meta["num"] if "2015q3"<=q<="2026q3.parquet"):
        for table in ("pre","num","sub"):
            path = folder/f"fsd-{table}-{quarter}"
            origin = meta[table][quarter]
            expected = origin.get("lfs",{}).get("oid")
            with path.open("rb") as handle:
                if expected:
                    digest = hashlib.file_digest(handle,"sha256").hexdigest()
                    if digest != expected:
                        raise ValueError(f"SHA-256 mismatch: {path}")
                else:
                    data = handle.read()
                    if hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest() != origin["oid"]:
                        raise ValueError(f"Git blob mismatch: {path}")
                    digest = hashlib.sha256(data).hexdigest()
            digests[origin["path"]] = digest
            db.read_parquet(str(path)).create_view(table,replace=True)
        q = db.execute("""WITH observations AS (SELECT s.cik,p.adsh,s.period,s.filed,p.report,n.uom,cast(p.line as int) line,
           p.tag,p.plabel,coalesce(n.segments,'') segment,cast(n.value AS DOUBLE) value FROM pre p JOIN sub s ON s.adsh=p.adsh
           JOIN num n ON n.adsh=p.adsh AND n.tag=p.tag AND n.version=p.version
           WHERE p.stmt='BS' AND p.inpth='0' AND n.qtrs='0' AND n.ddate=s.period AND n.value!=''
             AND coalesce(n.coreg,'')='' AND coalesce(n.segments,'') IN ('',
             'RelatedPartyTransactionsByRelatedParty=NonrelatedParty;','RelatedPartyTransactionsByRelatedParty=RelatedParty;')
             AND regexp_full_match(n.uom,'[A-Z]{3}')
             AND s.form IN ('10-K','10-K/A','10-Q','10-Q/A','20-F','40-F','6-K')
             AND s.cik IN (SELECT cik FROM securities))
           SELECT cik,adsh,period,filed,report,uom,line,tag,plabel,
             CASE WHEN count(distinct value) FILTER(WHERE segment='')=1 THEN max(value) FILTER(WHERE segment='')
               WHEN count(*) FILTER(WHERE segment='')=0 AND count(distinct segment)=2 AND count(*)=2
               THEN sum(value) END amount FROM observations GROUP BY ALL HAVING amount IS NOT NULL
           ORDER BY 1,2,3,4,5,6,7""")
        def stream():
            while batch:=q.fetchmany(30000):
                yield from batch
        for key,group in itertools.groupby(stream(),key=lambda r:r[:6]):
            cik,acc,period,filed,report,unit = key
            proof = balance([r[7:] for r in group])
            if proof and any(proof[k]!="" for k in ("cash","equity","total_equity")):
                source=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-','')}/{acc}-index.htm"
                record=dict(period=iso(period),filed=iso(filed),currency=unit,source=source,**proof)
                all_proofs[cik][acc,unit] = record
    if not any(all_proofs.values()):
        raise ValueError("No reconciled SEC balance sheets")
    temporary = target.with_suffix(".building")
    with zipfile.ZipFile(temporary,"w",zipfile.ZIP_DEFLATED) as archive:
        for cik,rows in all_proofs.items():
            buf=io.StringIO(newline="")
            w=csv.DictWriter(buf,FIELDS);w.writeheader();w.writerows(rows.values())
            archive.writestr(cik+"/debt.csv",buf.getvalue())
        archive.writestr("sources.json",json.dumps(dict(source=SOURCE,mirror=MIRROR,sha256=digests)))
    os.replace(temporary,target)
    print(len(all_proofs),"issuers;",sum(len(r) for r in all_proofs.values()),"verified balance sheets")


if __name__=="__main__":
    build(Path(sys.argv[1]),Path(sys.argv[2]))
