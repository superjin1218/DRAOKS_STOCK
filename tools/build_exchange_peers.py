"""Index SEC-listed issuers and their latest annual income statements from the verified bulk archive."""
import argparse
import csv
import sys
from collections import defaultdict
from datetime import date,timedelta
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import _write_csv


def build(folder,data):
    if (folder/"python").exists():
        sys.path.insert(0,str(folder/"python"))
    import duckdb
    db=duckdb.connect()
    db.execute("SET threads=3")
    db.execute("SET memory_limit='1GB'")
    for rel,path in (("us","Facts_UsGaap"),("international","Facts_IfrsFull"),("listing","cik-latest")):
        db.read_parquet(str(folder/(path+".parquet"))).create_view(rel)
    roster=db.execute("""SELECT CAST(cik AS VARCHAR),ticker,company_name,exchange FROM listing WHERE exchange IN
        ('Nasdaq','NYSE','NYSE American','NYSE Arca') AND regexp_full_match(ticker,'[A-Z0-9.-]{1,12}') ORDER BY cik,length(ticker),ticker""").fetchall()
    # The financial observations belong to an issuer. Do not count different
    # preferred/warrant units or classes of one company as multiple peers.
    names={}
    for cik,symbol,name,exchange in roster:
        names.setdefault(cik,(symbol,name,exchange))
    db.execute("CREATE TABLE selected(cik VARCHAR PRIMARY KEY)")
    db.executemany("INSERT INTO selected VALUES (?)",[(k,) for k in names])
    cutoff=(date.today()-timedelta(days=365*3)).isoformat()
    base="""SELECT ltrim(substr(source_folder,4,10),'0') AS cik,item,start,"end",filed,unit_type,accn,CAST(val_dec AS DOUBLE) AS value
        FROM {} WHERE item IN ('Revenues','Revenue','SalesRevenueNet','RevenueFromContractWithCustomerExcludingAssessedTax',
        'OperatingIncomeLoss','ProfitLossFromOperatingActivities','InterestAndFeeIncomeLoansAndLeases','InterestIncomeExpenseNet')
        AND "end">=? AND form IN ('10-K','10-K/A','20-F','20-F/A','40-F','40-F/A') AND val_dec IS NOT NULL
        AND regexp_full_match(unit_type,'[A-Z]{{3}}') AND try_cast("end" AS DATE)-try_cast(start AS DATE) BETWEEN 345 AND 378"""
    rows=db.execute("""WITH raw AS ("""+base.format("us")+" UNION ALL "+base.format("international")+""")
        SELECT raw.* FROM raw JOIN selected USING (cik)
        QUALIFY row_number() OVER (PARTITION BY cik,item,start,"end",filed,unit_type ORDER BY accn DESC)=1
        ORDER BY cik,"end",filed""",[cutoff,cutoff]).fetchall()
    concepts=defaultdict(dict)
    priorities={"Revenues":0,"Revenue":0,"SalesRevenueNet":1,"RevenueFromContractWithCustomerExcludingAssessedTax":2}
    banks=set()
    for cik,tag,start,end,filed,unit,accn,val in rows:
        if tag.startswith("Interest"):
            banks.add(cik)
            continue
        if filed>date.today().isoformat():
            continue
        candidate=concepts[cik].setdefault((end,filed,accn,unit),{})
        if tag in priorities:
            if priorities[tag]<candidate.get("priority",9):
                candidate.update(revenue=val,priority=priorities[tag])
        else:
            candidate["op"]=val
    records=[]
    for cik,(symbol,name,exchange) in names.items():
        pts={k:v for k,v in concepts.get(cik,{}).items() if v.get("revenue",0)>0}
        record=dict(cik=cik,ticker=symbol,name=name,exchange=exchange,period="",filed="",currency="",annual_operating_margin=None,
                    annual_revenue_growth=None,source="",identity_source="https://data.sec.gov/submissions/CIK"+cik.zfill(10)+".json")
        if pts:
            # Equal source-period variants translated into display currency are
            # insufficient to identify one native denominator, so omit ratios.
            day=max(k[0] for k in pts)
            latest=[k for k in pts if k[0]==day]
            reported=max(k[1] for k in latest)
            latest=[k for k in latest if k[1]==reported]
            end,filed,acc,unit=k=max(latest)
            qual=(date.today()-date.fromisoformat(end)).days<800 and len({x[3] for x in latest})==1 and cik not in banks
            r=pts[k]
            prior=[x for x in pts if x[3]==unit and x[1]<=filed and 345<=(date.fromisoformat(end)-date.fromisoformat(x[0])).days<=378]
            record.update(period=end,filed=filed,currency=unit,source=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-','')}/{acc}-index.htm")
            if qual:
                record["annual_operating_margin"]=100*r["op"]/r["revenue"] if r.get("op") is not None else None
                record["annual_revenue_growth"]=100*(r["revenue"]/pts[max(prior)]["revenue"]-1) if prior else None
        records.append(record)
    if records:
        _write_csv(data/"exchange_peer_metrics.csv",list(records[0]),records)
    return len(records),sum(r["annual_operating_margin"] is not None or r["annual_revenue_growth"] is not None for r in records)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,default=ROOT/".cache"/"roic")
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    args=parser.parse_args()
    print(build(args.source,args.data),flush=True)
