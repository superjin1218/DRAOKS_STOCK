"""Match listed banks to insured institutions and compare the same quarter's lending books."""
import argparse
import csv
import gzip
import json
import math
import re
import sys
from datetime import date
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlencode

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import _csv,_write_csv
from tools.collect_research_filings import get

LOANS={"LNCI":"기업대출","LNRENRES":"비농업 비주거 부동산 대출","LNRERES":"1~4가구 주택담보대출",
       "LNREMULT":"다세대 주택담보대출","LNRECONS":"건설·개발 대출","LNAG":"농업대출"}
FIELDS="CERT,NAME,REPDTE,ASSET,DEP,EQ,NETINC,LNLSGR,ROA,ROE,NIMY,"+",".join(LOANS)


def endpoint(table,**params):
    return "https://api.fdic.gov/banks/"+table+"?"+urlencode(dict(**params,format="json"))


def fetch(cache):
    cache.mkdir(parents=True,exist_ok=True)
    period=json.loads(get(endpoint("financials",fields="REPDTE",sort_by="REPDTE",sort_order="DESC",limit=1)))["data"][0]["data"]["REPDTE"]
    for table,params in [("institutions",dict(filters="ACTIVE:1",fields="CERT,NAME,STALP,CITY,NAMEHCR,RSSDHCR")),
                         ("financials",dict(filters=f"REPDTE:{period}",fields=FIELDS))]:
        url=endpoint(table,**params,limit=10000)
        raw=json.loads(get(url))
        if len(raw.get("data",()))<1000:
            raise ValueError(f"{table} returned an incomplete population")
        (cache/(table+".json.gz")).write_bytes(gzip.compress(json.dumps(raw).encode()))


def normalize(name):
    name=re.sub(r"\b(?:incorporated|inc|corporation|corp|company|co)\.?$","",name.casefold().strip())
    # Common abbreviations in FDIC's regulatory holding company names.
    words={"bcorp":"bancorp","bcshrs":"bancshares","bshrs":"bancshares","finl":"financial","cmnty":"community"}
    return "".join(words.get(w,w) for w in re.findall("[a-z0-9]+",name))


def build(data,cache):
    def rows(name):
        return [r["data"] for r in json.loads(gzip.decompress((cache/(name+".json.gz")).read_bytes()))["data"]]
    banklist=rows("institutions")
    by_holding=defaultdict(list)
    by_bank=defaultdict(list)
    for b in banklist:
        by_bank[normalize(b["NAME"])].append(b)
        if b.get("NAMEHCR"):
            by_holding[normalize(b["NAMEHCR"])].append(b)
    by_cert={str(b["CERT"]):b for b in banklist}
    financial={str(b["CERT"]):b for b in rows("financials")}
    bank_reviews = _csv(data/"fdic_bank_review.csv")
    direct={r["ticker"]:str(r["cert"]) for r in bank_reviews}
    # Direct-bank regulatory earnings use the same Call Report release as the peer book.
    for review in bank_reviews:
        cert = review["cert"]
        bank = by_cert.get(cert,{})
        point = financial.get(cert,{})
        metrics = {"assets_usd_thousands":"ASSET","deposits_usd_thousands":"DEP",
                   "equity_usd_thousands":"EQ","net_income_ytd_usd_thousands":"NETINC"}
        if bank.get("STALP")!=review["state"] or any(point.get(key) is None for key in metrics.values()):
            continue
        period = str(point["REPDTE"])[:10].replace("-","")
        when = f"{period[:4]}-{period[4:6]}-{period[6:]}"
        if len(period)==8 and when>=review["period"]:
            review.update({name:point[key] for name,key in metrics.items()})
            review.update(period=when,source=endpoint("financials",filters=f"CERT:{cert} AND REPDTE:{period}",fields=FIELDS,limit=1))
    if bank_reviews:
        _write_csv(data/"fdic_bank_review.csv",list(bank_reviews[0]),bank_reviews)
    banktypes={"Banks","Major Banks","Commercial Banks","Savings Institutions"}
    eligible={r["ticker"] for r in _csv(data/"nasdaq_industries.csv") if r["industry"] in banktypes}
    profiles=[]
    for stock in _csv(data/"universe.csv"):
        ticker=stock["ticker"]
        if ticker not in direct and ticker not in eligible:
            continue
        if ticker in direct:
            entity=by_cert.get(direct[ticker])
            scope="listed_bank"
        else:
            sub=data.parent/".cache"/"filing-research"/"submissions"/(stock["cik"]+".json.gz")
            if not sub.exists():
                continue
            sec=json.loads(gzip.decompress(sub.read_bytes()))
            state=sec.get("addresses",{}).get("business",{}).get("stateOrCountry")
            holding=by_holding[normalize(stock["name"])]
            scope="single_insured_subsidiary"
            if not holding:
                holding=[r for r in by_bank[normalize(stock["name"])] if r["STALP"]==state and not r.get("NAMEHCR")]
                scope="listed_bank"
            if len(holding)!=1 or holding[0]["STALP"]!=state:
                continue
            entity=holding[0]
        if not entity:
            continue
        cert=str(entity["CERT"])
        point=financial.get(cert,{})
        loans=point.get("LNLSGR")
        if not loans or not point.get("ASSET") or not point.get("DEP") or any(point.get(k) is None for k in LOANS):
            continue
        shares={k:float(point.get(k,0) or 0)/loans for k in LOANS}
        if max(shares.values())<.15:
            continue
        when=str(point["REPDTE"])[:10]
        if len(when)==8:
            when=when[:4]+"-"+when[4:6]+"-"+when[6:]
        source=endpoint("financials",filters=f"CERT:{cert} AND REPDTE:{point['REPDTE']}",fields=FIELDS,limit=1)
        profiles.append(dict(ticker=ticker,cik=stock["cik"],name=stock["name"],cert=cert,bank=entity["NAME"],
             state=entity["STALP"],scope=scope,period=when,assets=point["ASSET"],deposit_assets=100*point["DEP"]/point["ASSET"],
             net_interest_margin_fdic=point.get("NIMY"),regulated_roa=point.get("ROA"),regulated_roe=point.get("ROE"),
             **shares,source=source,identity_source=endpoint("institutions",filters=f"CERT:{cert}",fields="CERT,NAME,STALP,NAMEHCR,RSSDHCR",limit=1)))
    compared=[]
    for a in profiles:
        rank=[]
        lead=max(LOANS,key=lambda k:a[k])
        for b in profiles:
            if a["cert"]==b["cert"] or a["period"]!=b["period"] or max(LOANS,key=lambda k:b[k])!=lead:
                continue
            size=abs(math.log(a["assets"]/b["assets"]))
            mix=sum(abs(a[k]-b[k]) for k in LOANS)
            if size>math.log(6) or mix>.55 or abs(a["deposit_assets"]-b["deposit_assets"])>18:
                continue
            rank.append((mix+.11*size+.04*(a["state"]!=b["state"]),b))
        for _,b in sorted(rank,key=lambda x:(x[0],x[1]["ticker"]))[:6]:
            compared.append(dict(ticker=a["ticker"],peer=b["ticker"],lead=LOANS[lead],weight=100*a[lead],peer_weight=100*b[lead]))
    if profiles:
        _write_csv(data/"fdic_profiles.csv",list(profiles[0]),profiles)
        _write_csv(data/"fdic_peers.csv",["ticker","peer","lead","weight","peer_weight"],compared)
    return len(profiles),len(compared)


def sector_history(data):
    from filing_window import bounds
    first,last=bounds()
    institutions={r["cert"]:r for r in _csv(data/"fdic_profiles.csv")}
    for r in _csv(data/"fdic_bank_review.csv"):
        institutions.setdefault(r["cert"],dict(bank=r["name"],ticker=r["ticker"],cik="",cert=r["cert"],scope="listed_bank"))
    output={}
    all_certs=sorted(institutions)
    for i in range(0,len(all_certs),30):
        certs=all_certs[i:i+30]
        query="("+" OR ".join("CERT:"+cert for cert in certs)+f") AND REPDTE:[{first.replace('-','')} TO {last.replace('-','')}]"
        result=json.loads(get(endpoint("financials",filters=query,fields=FIELDS,limit=1000)))
        if result.get("meta",{}).get("total")!=len(result.get("data",[])):
            raise ValueError("FDIC 기간 조회 건수 불일치")
        for item in result["data"]:
            row=item["data"]; cert=str(row["CERT"]); raw=str(row["REPDTE"]).replace("-","")
            period=date.fromisoformat(raw[:4]+"-"+raw[4:6]+"-"+raw[6:8]).isoformat()
            if cert not in certs or not first<=period<=last or (cert,period) in output:raise ValueError("FDIC 기관 또는 기준분기 불일치")
            bank=institutions[cert]; loans=row.get("LNLSGR")
            output[cert,period]=dict(cert=cert,ticker=bank["ticker"],cik=bank["cik"],bank=row["NAME"],scope=bank["scope"],
                period=period,available=result["meta"]["index"]["createTimestamp"][:10],net_interest_margin_fdic=row.get("NIMY"),**{code:row[code]/loans if row.get(code) is not None and loans and loans>0 else None for code in LOANS},
                source=endpoint("financials",filters=f"CERT:{cert} AND REPDTE:{raw}",fields=FIELDS,limit=1))
    if not output or max(r["period"] for r in output.values())<max(r["period"] for r in _csv(data/"fdic_profiles.csv")):
        raise ValueError("FDIC 시계열 최신 분기 확인 필요")
    values=list(output.values())
    _write_csv(data/"fdic_sector_history.csv",list(values[0]),sorted(values,key=lambda r:(r["ticker"],r["period"])))
    return len({r["cert"] for r in values}),len(values)


def deposit_shares(data):
    """Use every office's reported deposits, including banks outside the listed universe."""
    from filing_window import bounds
    first,last=bounds()
    banks={r["cert"]:r for r in (*_csv(data/"fdic_profiles.csv"),*_csv(data/"fdic_bank_review.csv"))}
    identities={r["ticker"]:r["cik"] for r in _csv(data/"universe.csv")}
    path=data/"fdic_deposit_shares.csv"
    previous=_csv(path); output=[]
    for year in range(int(first[:4]),int(last[:4])+1):
        period=f"{year}-06-30"
        if not first<=period<=last:continue
        filters=f"YEAR:{year}"
        params=dict(filters=filters,sort_by="UNINUMBR",sort_order="ASC",fields="YEAR,CERT,NAMEFULL,ID,DEPSUMBR,STALPBR",total_fields="DEPSUMBR")
        check=json.loads(get(endpoint("sod",**params,limit=1)))
        if not check["meta"]["total"]:continue
        index=check["meta"]["index"]["name"]
        same=[r for r in previous if r["period"]==period and r.get("version")==index]
        if same and banks.keys()=={r["cert"] for r in same} and all(identities.get(r["ticker"])==r["cik"] and r["area"] in ("ALL",banks[r["cert"]]["state"]) for r in same):
            output.extend(same);continue
        offices=set(); totals=defaultdict(int); held=defaultdict(int); names={}
        for offset in range(0,check["meta"]["total"],10000):
            page=json.loads(get(endpoint("sod",**params,limit=10000,offset=offset)))
            if page["meta"]["index"]["name"]!=index or page["meta"]["total"]!=check["meta"]["total"]:raise ValueError("FDIC 예금조사 버전 변경")
            for entry in page["data"]:
                r=entry["data"]; branch=r["ID"]; cert=str(r["CERT"]); deposits=r["DEPSUMBR"]; state=r.get("STALPBR")
                if branch in offices or r["YEAR"]!=year or deposits is None:raise ValueError("FDIC 중복·기준일·예금 값 확인 필요")
                offices.add(branch);totals["ALL"]+=deposits
                if state:totals[state]+=deposits
                if cert in banks:
                    held[cert,"ALL"]+=deposits;names[cert]=r["NAMEFULL"]
                    if state:held[cert,state]+=deposits
        if len(offices)!=check["meta"]["total"] or totals["ALL"]!=check["totals"]["DEPSUMBR"]:raise ValueError("FDIC 전체 지점·예금 총액 대사 실패")
        for cert,name in names.items():
            bank=banks[cert]
            for area in ("ALL",bank["state"]):
                numerator=held[cert,area]; denominator=totals[area]
                if not denominator or not 0<=numerator<=denominator:continue
                area_filter=filters if area=="ALL" else filters+" AND STALPBR:"+area
                fields=dict(fields="CERT,NAMEFULL,STALPBR,DEPSUMBR",total_fields="DEPSUMBR",limit=1)
                output.append(dict(cik=identities[bank["ticker"]],ticker=bank["ticker"],cert=cert,bank=name,area=area,period=period,
                    numerator=numerator,denominator=denominator,filed=check["meta"]["index"]["createTimestamp"][:10],version=index,
                    source=endpoint("sod",filters=area_filter+" AND CERT:"+cert,**fields),denominator_source=endpoint("sod",filters=area_filter,**fields)))
    if output:_write_csv(path,list(output[0]),sorted(output,key=lambda r:(r["ticker"],r["period"],r["area"])))
    return len({r["cert"] for r in output}),len(output)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--cache",type=Path,default=ROOT/".cache"/"fdic-peers")
    parser.add_argument("--cached",action="store_true")
    parser.add_argument("--sector-history",action="store_true",help="Read the last 36 months of bank-level operating ratios for the mapped insured institutions.")
    options=parser.parse_args()
    if options.sector_history:
        print(sector_history(options.data),flush=True)
        print("deposit market shares",deposit_shares(options.data),flush=True)
    else:
        if not options.cached:
            fetch(options.cache)
        print(build(options.data,options.cache),flush=True)
