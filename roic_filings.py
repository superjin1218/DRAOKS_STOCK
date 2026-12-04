"""Borrowing captions in four issuers' consolidated SEC balance sheets."""
import re
import csv
import io
import zipfile
from datetime import date
from pathlib import Path
from collections import defaultdict
from contextlib import nullcontext

from bs4 import BeautifulSoup


ISSUERS = {"1318605", "320193", "789019", "707549"}


def statement_observations(cik, data_dir, rows, archive=None):
    """Map month-rounded face-statement dates back to the exact SEC Companyfacts fiscal date."""
    path = Path(data_dir)/"roic_statements.zip"
    if archive is None and not path.exists():
        return []
    key = str(int(cik))+"/debt.csv"
    with (zipfile.ZipFile(path) if archive is None else nullcontext(archive)) as archive:
        if key not in archive.NameToInfo:
            return []
        with archive.open(key) as f:
            proofs = list(csv.DictReader(io.TextIOWrapper(f,encoding="utf-8")))
    anchors = defaultdict(set)
    for row in rows:
        if row["start"] or row["metric"] not in {"cash","equity","total_equity"}:
            continue
        acc = row["source"].split("/")[-2]
        anchors[acc,row["filed"],row["currency"],row["metric"],float(row["value"])].add(row["end"])
    observations = []
    for p in proofs:
        possible = set()
        for metric in ("cash","equity","total_equity"):
            if p[metric] != "":
                acc = p["source"].split("/")[-2]
                possible.update(anchors[acc,p["filed"],p["currency"],metric,float(p[metric])])
        rounded = date.fromisoformat(p["period"])
        matches = [day for day in possible if abs((date.fromisoformat(day)-rounded).days)<=15]
        if len(matches)==1:
            obs = {k:p[k] for k in ("metric","filed","value","currency","source")}
            observations.append(dict(obs,start="",end=matches[0],priority=0))
    return observations


def companyfacts_debt(payload, cik):
    """Reuse the four audited issuers' statement layouts when the new totals still reconcile."""
    cik = str(int(cik))
    if cik not in ISSUERS:
        return []
    tags = """LiabilitiesCurrent Liabilities AccountsPayableCurrent OtherLiabilitiesCurrent
        ContractWithCustomerLiabilityCurrent EmployeeRelatedLiabilitiesCurrent AccruedIncomeTaxesCurrent
        ShortTermBorrowings CommercialPaper OtherShortTermBorrowings LongTermDebtCurrent LongTermDebtNoncurrent
        FinanceLeaseLiability AccruedLiabilitiesCurrent LongTermDebtAndCapitalLeaseObligationsCurrent
        LongTermDebtAndCapitalLeaseObligations OtherLiabilitiesNoncurrent ContractWithCustomerLiabilityNoncurrent
        DebtCurrent FinanceLeaseLiabilityCurrent FinanceLeaseLiabilityNoncurrent LongTermDebt""".split()
    reported = defaultdict(dict)
    ns = payload.get("facts",{}).get("us-gaap",{})
    for tag in tags:
        for fact in ns.get(tag,{}).get("units",{}).get("USD",[]):
            if fact.get("start") or fact["end"] < "2020-01-01" or fact.get("form","").split("/")[0] not in {"10-Q","10-K"}:
                continue
            key = fact["end"], fact["filed"], fact["accn"]
            reported[key][tag] = fact["val"]
    out = []
    for (end, filed, accession), v in reported.items():
        metric = "verified_gross_debt"
        try:
            if cik == "1318605":
                # Tesla's debt-note figures exclude finance leases. Their sum must match
                # the noncurrent debt-and-leases balance independently of that note.
                noncurrent = v["LongTermDebt"] + v["FinanceLeaseLiabilityNoncurrent"]
                if noncurrent != v["Liabilities"] - v["LiabilitiesCurrent"] - v["OtherLiabilitiesNoncurrent"] - v["ContractWithCustomerLiabilityNoncurrent"]:
                    continue
                amount = noncurrent + v["DebtCurrent"] + v["FinanceLeaseLiabilityCurrent"]
            elif cik == "707549":
                current = v["LongTermDebtAndCapitalLeaseObligationsCurrent"]
                if current + v["AccountsPayableCurrent"] + v["AccruedLiabilitiesCurrent"] + v["ContractWithCustomerLiabilityCurrent"] != v["LiabilitiesCurrent"]:
                    continue
                amount = current + v["LongTermDebtAndCapitalLeaseObligations"]
            else:
                other = v["AccountsPayableCurrent"] + v["OtherLiabilitiesCurrent"] + v["ContractWithCustomerLiabilityCurrent"]
                if cik == "789019":
                    other += v["EmployeeRelatedLiabilitiesCurrent"] + v["AccruedIncomeTaxesCurrent"]
                    short = v.get("ShortTermBorrowings",v.get("CommercialPaper",0))
                else:
                    short = v.get("OtherShortTermBorrowings",v.get("CommercialPaper",0))
                current = short + v["LongTermDebtCurrent"]
                if current + other != v["LiabilitiesCurrent"]:
                    continue
                amount = current + v["LongTermDebtNoncurrent"]
                if "FinanceLeaseLiability" in v:
                    amount += v["FinanceLeaseLiability"]
                else:
                    metric = "verified_borrowings_ex_leases"
        except KeyError:
            continue
        source = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-','')}/{accession}-index.htm"
        out.append(dict(metric=metric,start="",end=end,filed=filed,value=amount,currency="USD",source=source,priority=3))
    return out


def balance_debt(page, filing, cik, rows):
    """Verify a current-period consolidated balance sheet against its SEC XBRL cash fact."""
    end, filed = filing["report"], filing["date"]
    cash = {float(r["value"]) for r in rows if r["metric"] == "cash" and r["end"] == end
            and r["filed"] == filed and r["currency"] == "USD"}
    if not cash or str(cik) not in ISSUERS:
        return []
    soup = BeautifulSoup(page, "lxml")
    for table in soup.find_all("table"):
        entries = []
        for tr in table.find_all("tr"):
            cells = [td for td in tr.find_all(["td", "th"], recursive=False) if td.get_text(strip=True)]
            if len(cells) < 2:
                continue
            label = " ".join(cells[0].stripped_strings).lower().strip(" :")
            value = tr.find(lambda tag: tag.name.lower().endswith(":nonfraction"))
            if not value or value.get("xsi:nil", "").lower() == "true":
                continue
            raw = value.get_text(strip=True).replace(",", "").strip("$ ()")
            if not re.fullmatch(r"[\d.]+|[–—-]",raw):
                continue
            amount = 0.0 if raw in "–—-" else float(raw) * 10 ** int(value.get("scale",0))
            entries.append((label, amount))
        assets = next((i for i, (label, _) in enumerate(entries) if label == "total assets"), None)
        current = next((i for i, (label, _) in enumerate(entries) if label == "total current liabilities"), None)
        total = next((i for i, (label, _) in enumerate(entries) if label == "total liabilities"), None)
        if None in (assets, current, total) or not assets < current < total:
            continue
        if not any(label == "cash and cash equivalents" and value in cash for label, value in entries[:assets]):
            continue
        # Current liabilities are individually displayed. Reconcile them before accepting
        # a quarter that omitted a separate short-term-debt line (such as Microsoft).
        current_rows = entries[assets+1:current]
        if abs(sum(v for _, v in current_rows) - entries[current][1]) > 1:
            continue
        debt = []
        for label, value in current_rows + entries[current+1:total]:
            if label.startswith("total ") or "operating lease" in label:
                continue
            if re.search(r"\b(?:debt|borrowings?|commercial paper|promissory notes|solar bonds|senior notes|credit facility|term loans?)\b",label):
                debt.append((label,value))
        if not debt or not any("debt" in label or "senior notes" in label for label,_ in debt):
            continue
        metric = "verified_gross_debt"
        amount = sum(value for _,value in debt)
        if str(cik) in {"320193", "789019"} and not any("leases" in label for label,_ in debt):
            lease = next((float(r["value"]) for r in rows if r["metric"] == "finance_lease_liability"
                          and r["end"] == end and r["filed"] == filed and r["currency"] == "USD"), None)
            if lease is None:
                metric = "verified_borrowings_ex_leases"
            else:
                amount += lease
        return [dict(metric=metric,start="",end=end,filed=filed,value=amount,currency="USD",
                     source=filing["url"],priority=0)]
    return []
