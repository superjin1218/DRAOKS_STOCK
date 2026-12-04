"""Check potential NYSE peers against their own annual filings and the same product criteria."""
import argparse
import gzip
import json
import re
import sys
from datetime import date,timedelta
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import operating_markets as markets
from market_data import _csv,_write_csv,sec_submission_matches
from tools.collect_research_filings import get,_blocks,write
from tools.review_listed_businesses import inspect,FIELDS

# Discovery universe only. A ticker becomes a peer after an independent filing match.
SCREEN="""JPM BAC WFC USB PNC KEY CMA FITB CFG RF MTG RDN ALL TRV CB HIG RNR RGA LNC MET PRU
BEN TROW BLK STT BK RJF LPLA IBKR WU TOST FIS SYF FNF MCO SPGI BX KKR C OMF COF
PLD REXR FR STAG EQR AVB MAA ESS CPT PSA EXR CUBE FRT REG KIM SPG O NNN VICI HLT H MAR
DRI EAT TXRH CBRL DIN MCD YUM QSR SHA K DPZ WEN CAKE BROS CAVA SHAK PZZA BJ WMT KR ACI
KO KDP MNST STZ TAP SAM DEO FLO KHC GIS HRL TSN SJM CAG KMX AN ABG LAD GPI PAG
FRO DHT STNG TNK INSW TNP GNK SBLK ZIM MATX KEX XPO ODFL SAIA KNX GXO EXPD CHRW
GE RTX TDG HEI AIR WCC GWW DOV IR XYL FLS MWA ETN PWR ACM J AOS CARR TT WSO UFI BDC GLW
EOG COP OXY DVN EQT CNX KMI OKE WMB TRGP SLB HAL DO NE AWK WTRG SJW AWR NEE AES
WM RSG WCN CLH MAN RHI KFY ADP TOL PHM LEN DHI BCC ATR PKG IP AVY CCK OI PPG SHW
CF MOS NTR ENTG APD ALB CE DOW EMN DLB TTWO EA SONY WMG NYT NWSA OMC IPG""".split()


def build(data):
    from industry_roles import promote_listed_sources
    promote_listed_sources(data)
    local={r["cik"] for r in _csv(data/"universe.csv") if r["cik"]}
    cache=data.parent/".cache"/"operating-peer-filings"
    cache.mkdir(parents=True,exist_ok=True)
    peers=[r for r in _csv(data/"exchange_peer_metrics.csv") if r["ticker"] in SCREEN and r["cik"] not in local]
    old=_csv(data/"operating_external_roles.csv");discovered=[];failed=set()
    labels={r["code"]:r["name_ko"] for r in markets.rules()}
    cutoff=(date.today()-timedelta(days=560)).isoformat()
    for company in peers:
        cik=company["cik"];symbol=company["ticker"]
        try:
            ref=cache/(cik+".json")
            if not ref.exists() or date.fromtimestamp(ref.stat().st_mtime)<date.today():
                write(ref,get("https://data.sec.gov/submissions/CIK"+cik.zfill(10)+".json"))
            sub=json.loads(ref.read_bytes())
            if not sec_submission_matches(sub,symbol,cik,data):continue
            src=sub["filings"]["recent"]
            i=next((i for i,f in enumerate(src["form"]) if f in {"10-K","20-F","40-F"} and cutoff<=src["filingDate"][i]<=date.today().isoformat()),None)
            if i is None:continue
            acc=src["accessionNumber"][i];doc=src["primaryDocument"][i]
            if not re.fullmatch(r"[\w.%-]+\.html?",doc,re.I):continue
            url=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-','')}/{doc}"
            text=cache/(acc+".json.gz")
            if not text.exists():write(text,gzip.compress(json.dumps(_blocks(get(url))).encode(),compresslevel=3))
            blocks=json.loads(gzip.decompress(text.read_bytes()))
            found,exits=inspect(blocks,False)
            for code,(action,quote) in found.items():
                if code not in exits:discovered.append(dict(ticker=symbol,cik=cik,code=code,stage=markets.ACTIONS[action][0],detail=labels[code],date=src["filingDate"][i],source=url,quote=quote,scope="segment"))
        except (OSError,RuntimeError,ValueError,KeyError) as exc:
            failed.add(cik)
            if len(failed)<=5:print(symbol,str(exc)[:100],flush=True)
    discovered.extend(r for r in old if r["cik"] in failed and r["date"]>=cutoff)
    _write_csv(data/"operating_external_roles.csv",FIELDS,discovered)
    print("external SEC filings:",len(peers),"candidates,",len(failed),"unavailable,",len({r["cik"] for r in discovered}),"matched issuers,",len(discovered),"roles",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    build(parser.parse_args().data)
