"""Reconcile dated common-stock redemption facts against the actual SEC balance-sheet row."""
import argparse
import sys
from datetime import date,timedelta
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from filing_research import open_store
from market_data import _write_csv
from spac_peers import REDEEM,label_price

TAGS=("TemporaryEquityCarryingAmountAttributableToParent","TemporaryEquitySharesOutstanding","TemporaryEquityRedemptionPricePerShare")


def build(folder,data):
    if (folder/"python").exists():
        sys.path.insert(0,str(folder/"python"))
    import duckdb
    d=duckdb.connect()
    d.execute("SET threads=2")
    d.execute("SET memory_limit='700MB'")
    with open_store(data) as db:
        roster=[tuple(r) for r in db.execute("SELECT cik,ticker,name FROM issuers WHERE sic='6770'")]
    d.execute("CREATE TABLE roster(cik VARCHAR,ticker VARCHAR,name VARCHAR)")
    d.executemany("INSERT INTO roster VALUES (?,?,?)",roster)
    cutoff=(date.today()-timedelta(days=400)).isoformat()
    files=sorted(folder.glob("fsd-pre-*.parquet"))[-5:]
    d.read_parquet([str(f) for f in files]).create_view("pre")
    d.read_parquet([str(f.with_name(f.name.replace("-pre-","-sub-"))) for f in files]).create_view("sub")
    # The display label is the actual filer-supplied primary statement
    # caption, tying temporary equity specifically to public common shares.
    labels={acc:label for acc,label in d.execute("""SELECT adsh,MAX(plabel) FROM pre WHERE stmt='BS'
              AND tag=? AND lower(plabel) LIKE '%redemption%' GROUP BY adsh""",[TAGS[0]]).fetchall()
            if REDEEM.search(label) and "preferred" not in label.lower()}
    d.execute("CREATE TABLE selected(acc VARCHAR PRIMARY KEY)")
    d.executemany("INSERT INTO selected VALUES (?)",[(a,) for a in labels])
    d.read_parquet(str(folder/"Facts_UsGaap.parquet")).create_view("facts")
    all_values=d.execute("""SELECT cik,ticker,name,accn,filed,"end",item,unit_type,CAST(val_dec AS DOUBLE)
          FROM facts JOIN roster ON roster.cik=ltrim(substr(source_folder,4,10),'0') JOIN selected ON acc=accn
          JOIN (SELECT adsh,CAST(period AS VARCHAR) AS report_end FROM sub) s ON s.adsh=accn
          WHERE item=ANY(?) AND filed>=? AND "end">=? AND start IS NULL AND val_dec IS NOT NULL
          AND replace("end",'-','')=replace(s.report_end,'-','')
          AND form IN ('10-K','10-K/A','10-Q','10-Q/A')""",[list(TAGS),cutoff,cutoff]).fetchall()
    # The current balance and redemption price/shares must come from one
    # accession, one period and their specified XBRL units.
    grouped={}
    for cik,sym,name,acc,filed,period,tag,unit,value in all_values:
        if unit!=dict(zip(TAGS,("USD","shares","USD/shares")))[tag]:
            continue
        grouped.setdefault((cik,sym,name,acc,filed),{}).setdefault(period,{})[tag]=value
    records=[]
    for (cik,sym,name,acc,filed),periods in grouped.items():
        period=max(periods)
        v=periods[period]
        book=v.get(TAGS[0])
        if not book or book<=0:
            continue
        price=v.get(TAGS[2])
        shares=v.get(TAGS[1])
        direct=label_price(labels[acc],period)
        if not price and direct:
            price=direct
        basis="SEC 재무상태표 환매 대상 보통주 장부액"
        if price and price>0:
            basis+=" · 공시된 주당 환매가"
        elif shares and shares>0:
            price=book/shares
            basis+=" · 같은 날 환매 대상 장부액/공시된 환매 대상 발행 주식 수"
        else:
            price=None
        if price and shares and shares>0 and abs(book/shares-price)/price>.025:
            price=None
            basis="SEC 재무상태표 환매 대상 보통주 장부액 · 주당 금액 대조 미충족"
        records.append(dict(cik=cik,ticker=sym,name=name,period=period,filed=filed,redeemable_common_musd=book/1e6,
                   redemption_per_share=price,quote=labels[acc],basis=basis,source=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-','')}/{acc}-index.htm"))
    if records:
        _write_csv(data/"spac_redemptions.csv",list(records[0]),sorted(records,key=lambda r:(r["ticker"],r["period"],r["filed"])))
    return len(records),len({r["ticker"] for r in records}),sum(r["redemption_per_share"] is not None for r in records)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,default=ROOT/".cache"/"roic")
    p.add_argument("--data",type=Path,default=ROOT/"data")
    args=p.parse_args()
    print(build(args.source,args.data),flush=True)
