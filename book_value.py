"""Point-in-time common equity balances from issuer financial statements."""
from collections import defaultdict
from datetime import date


def reconciled_facts(payload, cik, cutoff):
    tags = ("StockholdersEquity", "PreferredStockSharesOutstanding", "CommonStockValue",
            "CommonStocksIncludingAdditionalPaidInCapital", "CommonStockIncludingAdditionalPaidInCapital",
            "AdditionalPaidInCapitalCommonStock", "RetainedEarningsAccumulatedDeficit",
            "AccumulatedOtherComprehensiveIncomeLossNetOfTax", "TreasuryStockCommonValue")
    reported = defaultdict(dict)
    outstanding = {}
    concepts = payload.get("facts", {}).get("us-gaap", {})
    for tag in tags:
        for unit, values in concepts.get(tag, {}).get("units", {}).items():
            for fact in values:
                end, filed = fact["end"], fact["filed"]
                if fact.get("start") or not cutoff <= end <= filed or fact.get("form","").split("/")[0] not in {"10-Q","10-K","20-F","40-F","6-K","8-K"}:
                    continue
                key = end, filed, fact["accn"]
                if tag=="PreferredStockSharesOutstanding" and unit=="shares":
                    outstanding[key] = fact["val"]
                elif len(unit)==3 and unit.isupper():
                    reported[key,unit][tag] = fact["val"]
    result = []
    for (key, unit), amounts in reported.items():
        equity = amounts.get("StockholdersEquity")
        if equity is None:
            continue
        verified = outstanding.get(key)==0
        retained = amounts.get("RetainedEarningsAccumulatedDeficit")
        if not verified and retained is not None:
            # Require the complete parent-equity total to tie exactly to reported
            # common balances. A difference of even one reporting unit is unresolved.
            paid_in = [amounts[k] for k in ("CommonStocksIncludingAdditionalPaidInCapital",
                       "CommonStockIncludingAdditionalPaidInCapital") if k in amounts]
            if "CommonStockValue" in amounts:
                paid_in.append(amounts["CommonStockValue"]+amounts.get("AdditionalPaidInCapitalCommonStock",0))
            other = amounts.get("AccumulatedOtherComprehensiveIncomeLossNetOfTax",0)
            treasury = amounts.get("TreasuryStockCommonValue",0)
            verified = any(capital+retained+other-treasury==equity for capital in paid_in)
        if verified:
            end,filed,accession = key
            source = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-','')}/{accession}-index.htm"
            result.append(dict(metric="verified_common_equity",start="",end=end,filed=filed,
                               value=equity,currency=unit,source=source,priority=0))
    return result


class BookValues:
    def __init__(self, rows, currency):
        self.statements = defaultdict(dict)
        for r in rows:
            if r["metric"] in {"equity","verified_common_equity","preferred"} and r["currency"]==currency and not r["start"]:
                self.statements[r["end"],r["filed"],r["source"],r.get("valid_before","")][r["metric"]]=float(r["value"])

    def at(self, day, last, *, filing_cutoff=None):
        known = [(end,filed,source,amounts) for (end,filed,source,until),amounts in self.statements.items()
                 if (filed <= filing_cutoff if filing_cutoff else filed < day) and end<=last and (not until or day<=until)]
        lower = date.fromisoformat(day).toordinal()-456
        equity_by_period = {}
        confirmed = []
        for end,filed,source,amounts in sorted(known):
            if date.fromisoformat(end).toordinal()<lower:
                continue
            parent = amounts.get("equity")
            if parent is not None:
                equity_by_period[end] = (parent,filed,source)
            common = amounts.get("verified_common_equity")
            if parent is not None and "preferred" in amounts:
                common = parent-amounts["preferred"]
            if common is not None:
                confirmed.append((end,filed,source,common,parent if parent is not None else common))
        for end,filed,source,common,parent in reversed(confirmed):
            # Reject a reconciliation superseded by a subsequently changed parent balance.
            if equity_by_period.get(end,(parent,))[0]!=parent:
                continue
            qualifier = "" if end==last else f"해당 분기 보통주자본 미확인 · {end} 공시 잔액 사용"
            return common,end,filed,source,qualifier
        if last in equity_by_period and not any("preferred" in r[3] for r in known):
            parent,filed,source = equity_by_period[last]
            return parent,last,filed,source,"지배기업 자본 기준 추정 · 우선주 차감 여부 미확인"
        return None,"","","",""
