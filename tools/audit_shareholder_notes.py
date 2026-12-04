"""Compare basic EPS notes with stored SEC common-income observations and replay priced issuers."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, timedelta
import io
from pathlib import Path
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import BASE, _Facts, _csv, _reporting_currency, _write_csv, last_valuation_day, load_prices
from financial_snapshot import valuation_facts


def member(archive,cik):
    key=f"{cik}/facts.csv"
    if key not in archive.NameToInfo:return []
    with archive.open(key) as file:
        return list(csv.DictReader(io.TextIOWrapper(file,encoding="utf-8-sig")))


def note_observations(base, archive, detail):
    roster={r["cik"]:r["ticker"] for r in _csv(base/"universe.csv")}
    fields="ticker cik start end filed currency reported priority status prior source".split()
    values=[]
    with zipfile.ZipFile(archive) as notes, zipfile.ZipFile(base/"shareholder_10y.zip") as old:
        for name in notes.namelist():
            if "/" not in name:continue
            cik=name.split("/")[0]
            earlier=member(old,cik)+_csv(base/cik/"shareholder_facts.csv")+_csv(base/cik/"shareholder_supplement.csv")
            known=defaultdict(list)
            for r in earlier:
                if r["metric"]=="cash_income":known[r["start"],r["end"],r["currency"]].append(r)
            for r in member(notes,cik):
                observations=known[r["start"],r["end"],r["currency"]]
                amount=float(r["value"])
                options=[x for x in observations if float(x["value"])==amount]
                prior=max(options or observations,key=lambda x:(-int(x["priority"]),x["filed"]),default={})
                status="matched" if options else "changed" if prior else "new"
                values.append(dict(ticker=roster.get(cik),cik=cik,start=r["start"],end=r["end"],filed=r["filed"],
                                   currency=r["currency"],reported=amount,priority=prior.get("priority"),status=status,
                                   prior=prior.get("value"),source=r["source"]))
    _write_csv(detail/"shareholder_eps_note_audit.csv",fields,values)
    counts=Counter((r["status"],"loss" if r["reported"]<0 else "gain" if r["reported"]>0 else "zero") for r in values)
    print("notes",dict(counts),flush=True)


def audit(base,archive,detail,as_of):
    roster={r["ticker"]:r["cik"] for r in _csv(base/"universe.csv")}
    outcomes=[]; disputes=[]
    counts=Counter()
    with zipfile.ZipFile(archive) as confirmed, zipfile.ZipFile(base/"shareholder_10y.zip") as prior:
        for pricefile in sorted((base/"prices").glob("*.csv")):
            ticker=pricefile.stem;cik=roster.get(ticker)
            if not cik:continue
            prices=load_prices(ticker,base)
            prices["history"]=[p for p in prices.get("history",[]) if p["date"]<=as_of]
            day=last_valuation_day(prices)
            if not day:continue
            cutoff=(date.fromisoformat(day)-timedelta(days=1)).isoformat()
            native=[*member(prior,cik),*_csv(base/cik/"shareholder_facts.csv")]
            native=[r for r in native if r["metric"]=="cash_income"]
            raw,index=valuation_facts(cik,base)
            original=[r for r in raw if r["metric"]!="cash_income"]+native
            data=member(confirmed,cik)
            final=raw
            cash=defaultdict(list)
            for r in native+[r for r in original if r["metric"]=="income" and int(r["priority"])==0]:
                cash[r["start"],r["end"],r["currency"]].append(r)
            for r in data:
                if r["filed"]>cutoff:continue
                rows=cash[r["start"],r["end"],r["currency"]]
                at=r["source"].rsplit("/",1)[0]
                same=[s for s in rows if s["source"].rsplit("/",1)[0]==at and s["filed"]==r["filed"]]
                by_date=[s for s in rows if s["filed"]<=r["filed"]]
                actual=float(r["value"]); counts["note_gain" if actual>0 else "note_loss" if actual<0 else "note_zero"]+=1
                if same:
                    if any(float(s["value"])==actual for s in same):
                        counts["same_filing_match"]+=1;continue
                    status="same_filing_difference"
                elif by_date:
                    best=max(by_date,key=lambda s:(int(s["priority"])==0,s["filed"]))
                    if float(best["value"])==actual:
                        counts["other_filing_match"]+=1;continue
                    status="different_filing_value"
                else:
                    counts["new_observation"]+=1;continue
                reference=max(same or by_date,key=lambda s:(int(s["priority"])==0,s["filed"]))
                counts[status]+=1
                disputes.append(dict(ticker=ticker,cik=cik,start=r["start"],end=r["end"],filed=r["filed"],
                                     currency=r["currency"],prior=reference["value"],reported=actual,
                                     comparison=status,prior_source=reference["source"],source=r["source"]))
            active=[r for r in final if r["filed"]<=cutoff and r["metric"] in {"revenue","income","cash_income","operating_income"}]
            currency=_reporting_currency(active,cutoff) if active else ""
            if not currency:continue
            after=_Facts(final,cutoff,currency)
            ends=[e for m in ("revenue","income","cash_income","operating_income") for e in after.flow[m].keys()|after.annual[m].keys() if e<=day]
            if not ends:continue
            end=max(ends);before=_Facts(original,cutoff,currency).trailing_common_income(end)
            result=after.trailing_detail("cash_income",end);value=result["value"] if result else None
            outcomes.append(dict(ticker=ticker,cik=cik,price_date=day,end=end,currency=currency,structured_common=before,
                                 with_notes=value,method=result["method"] if result else "",source=result["source"] if result else ""))
    _write_csv(detail/"shareholder_eps_price_audit.csv","ticker cik price_date end currency structured_common with_notes method source".split(),outcomes)
    _write_csv(detail/"shareholder_eps_note_differences.csv","ticker cik start end filed currency prior reported comparison prior_source source".split(),disputes)
    print("review",dict(counts),"priced",len(outcomes),"new",sum(r["structured_common"] is None and r["with_notes"] is not None for r in outcomes),
          "changed",sum(r["structured_common"] is not None and r["with_notes"] is not None and r["structured_common"]!=r["with_notes"] for r in outcomes))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data",type=Path,default=BASE)
    p.add_argument("--archive",type=Path);p.add_argument("--out",type=Path);p.add_argument("--as-of",default=date.today().isoformat())
    p.add_argument("--notes-only",action="store_true")
    args=p.parse_args()
    archive=args.archive or args.data/"shareholder_eps.zip"
    note_observations(args.data,archive,args.out or args.data)
    if not args.notes_only:audit(args.data,archive,args.out or args.data,args.as_of)
