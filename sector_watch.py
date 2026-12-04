"""Source-dated operating measures, market shares and directly described business lines."""
import csv
import json
import re
import sqlite3
from datetime import date,datetime
from functools import lru_cache
from pathlib import Path
from filing_window import bounds

VERSION = 4
DATA = Path(__file__).resolve().parent / "data"
ANNUAL = {"10-K", "20-F", "40-F", "F-1", "S-1", "424B4"}
DIALYSIS_PROVIDERS = {"927066","1333141"}


def window_start(end):
    return bounds(end)[0]


@lru_cache(maxsize=1)
def catalog():
    with (DATA/"sector_watch.tsv").open(encoding="utf-8", newline="") as stream:
        return tuple(csv.DictReader(stream, delimiter="\t"))


# Require a present-tense operating verb close to its object. An issuer can own
# an oilfield customer or insure a ship without operating either business.
BUSINESS = (
    ("FIN.INS.PC.SURETY", "보험 인수", r"(?:underwrite|issue|offer|write) (?:commercial |contract |specialty )?surety (?:bonds|insurance)"),
    ("FIN.INS.PC.WORKERS", "보험 인수", r"(?:underwrite|write|offer) workers[’']? compensation insurance"),
    ("IND.GRID.METER", "제품 제조", r"(?:manufacture|produce) (?:and (?:sell|market) )?(?:advanced |digital |smart )(?:electricity |electric |water |gas )?meters"),
    ("IND.GRID.XFMR", "제품 제조", r"(?:manufacture|produce) (?:and (?:sell|distribute) )?(?:large |distribution |power |electrical )+transformers"),
    ("IND.LOG.RAIL.LEASE", "시설·장비 임대", r"(?:lease (?:our |freight )?(?:railcars|rail cars) to|provide (?:freight )?(?:railcar|rail car) leasing services)"),
    ("IND.BUILD.DREDGE", "서비스 제공", r"(?:provide|perform|offer) (?:capital |maintenance |marine )?dredging (?:services|operations)"),
    ("CONS.RETAIL.CARWASH", "시설 운영", r"(?:own and operate|operate) (?:a (?:chain|network) of |express |(?:[0-9,]+) )*(?:car wash(?:es| locations| sites)|carwash locations)"),
    ("REAL.REIT.STUDENT", "부동산 보유·임대", r"(?:own and operate|own|lease out) (?:a portfolio of |off.campus |on.campus |(?:[0-9,]+) )*student housing (?:properties|communities|assets)"),
    ("REAL.REIT.MEDOFFICE", "부동산 보유·임대", r"(?:own|own and operate) (?:a portfolio of |outpatient |(?:[0-9,]+) )*medical office (?:buildings|properties)"),
    ("IND.BUILD.WATER", "서비스 제공", r"(?:construct|design and (?:build|construct)) (?:municipal |industrial )?(?:wastewater|drinking water|water) treatment (?:plants|facilities)"),
    ("HEALTH.CARE.DIAL", "시설 운영", r"(?:own and operate|operate) (?:a network of |outpatient |(?:[0-9,]+) )*(?:dialysis (?:centers|clinics)|kidney dialysis centers)"),
    ("CONS.HOSP.CRUISE", "크루즈 운항", r"(?:own and operate|operate) (?:a fleet of |(?:[0-9,]+) |ocean.?going )*(?:cruise ships|cruise lines)"),
    ("CONS.HOSP.PCCFA79C26F32", "탐험 크루즈 운항", r"(?:operate|offer) (?:small.ship |luxury |polar )?expedition cruises"),
    ("TECH.INFRA.MINING.BTC", "디지털 자산 채굴", r"(?:mine bitcoin|operate (?:our own |industrial.scale )?bitcoin mining (?:operations|facilities))"),
    ("CONS.RETAIL.WARE", "회원제 창고 매장 운영", r"(?:operate|own and operate) (?:a (?:chain|network) of |(?:[0-9,]+) )*membership warehouse (?:clubs|stores)"),
    ("CONS.FOOD.PDB2D673089F3", "제품 제조", r"(?:manufacture|produce)(?:,? and (?:market|sell))? dehydrated fruit and vegetable products"),
)
ROLE_PATTERN = re.compile(r"\b(?:we|our (?:company|business)|the company)\s+(?:primarily |also |currently )?(?:" +
                          "|".join(f"(?P<r{i}>{r[2]})" for i,r in enumerate(BUSINESS)) + r")\b", re.I)
BUSINESS_EXPRESSIONS = (
    ("FIN.INS.PC.SURETY","보험 인수",r"\b(?:we underwrite[^.;]{0,60}\bsurety (?:products|coverage|business|bonds)|our surety insurance operations, where we guarantee|our insurance operations consist of [^.;]{1,70}\bsurety\b)"),
    ("FIN.INS.PC.WORKERS","보험 인수",r"\b(?:we underwrite[^.;]{0,55}\bworkers[’']? compensation|our workers[’']? compensation insurance (?:business|segment) (?:writes|underwrites|provides))"),
    ("IND.LOG.RAIL.LEASE","시설·장비 임대",r"\b(?:we own a lease fleet of railcars|our wholly owned fleet of [^.;]{0,60}\brailcars is [^.;]{1,55}\brailcar lease fleets|our ownership of a lease fleet of [^.;]{0,60}\brailcars)"),
    ("IND.BUILD.DREDGE","서비스 제공",r"\bour (?:marine|dredging|construction) (?:business|segment|division) (?:provides|performs|offers) [^.;]{0,80}\bdredging(?: and [a-z ]{1,22})? services\b"),
    ("CONS.RETAIL.CARWASH","시설 운영",r"\b(?:we are (?:a|the) [^.;]{0,42}\b(?:car wash|carwash) (?:operator|chain)|our network of [^.;]{0,25}\b(?:car wash|carwash) locations|we own and operate [^.;]{0,38}\b(?:car wash|carwash) (?:locations|sites))"),
    ("REAL.REIT.MEDOFFICE","부동산 보유",r"\bour (?:real estate |property )?portfolio (?:includes|consists of|comprises) [^.;]{0,62}\bmedical office (?:buildings|properties)"),
    ("REAL.REIT.STUDENT","부동산 보유",r"\bour (?:real estate |property )?portfolio (?:includes|consists of|comprises) [^.;]{0,62}\bstudent housing (?:buildings|communities|properties)"),
    ("IND.GRID.METER","제품 제조",r"\b(?:we (?:design and |develop and )?manufacture [^.;]{0,65}\b(?:smart meters|smart electricity meters)|our (?:smart|electricity) meter manufacturing (?:operations|business) (?:includes|provides|supplies))"),
)
SELF_PATTERN=re.compile("|".join(f"(?P<b{i}>{r[2]})" for i,r in enumerate(BUSINESS_EXPRESSIONS)),re.I)
EXIT_PATTERN = re.compile(r"\b(?:we|the company) (?:have |has )?(?:divested|discontinued|ceased operating|completed the sale of) (?:our |its |the )?(?P<product>[^.;]{3,85}) (?:business|operations|division)\b",re.I)
EXIT_WORDS = {"FIN.INS.PC.SURETY":"surety", "FIN.INS.PC.WORKERS":"workers", "IND.GRID.METER":"smart meter",
              "IND.GRID.XFMR":"transformer", "IND.LOG.RAIL.LEASE":"railcar leasing", "IND.BUILD.DREDGE":"dredging",
              "CONS.RETAIL.CARWASH":"car wash", "REAL.REIT.STUDENT":"student housing", "REAL.REIT.MEDOFFICE":"medical office",
              "IND.BUILD.WATER":"water treatment", "HEALTH.CARE.DIAL":"dialysis", "CONS.HOSP.CRUISE":"cruise",
              "CONS.HOSP.PCCFA79C26F32":"expedition cruise", "TECH.INFRA.MINING.BTC":"bitcoin mining",
              "CONS.RETAIL.WARE":"membership warehouse", "CONS.FOOD.PDB2D673089F3":"dehydrated fruit"}
END_USE = re.compile(r"\b(?:for use in|(?:sold|marketed|supplied) (?:primarily )?to|serving customers in|for customers in)\s+([^.,;:]{3,100})",re.I)
SHARE = re.compile(r"\b(?:we (?:estimate(?:d)? (?:that )?we (?:held?|had|have)|(?:held|had|have)|accounted for)|our (?:estimated )?share (?:was|is|represented))\s+(?:a[n]? |approximately |about |an estimated |roughly )*(\d{1,3}(?:\.\d+)?)\s*%\s+(?:share )?of (?:the |total )?([^.;]{4,160})",re.I)
SHARE_BASIS = re.compile(r"\b(shipments?|unit sales|units sold|production capacity|capacity|passenger berths|dollar sales|retail sales|market sales|market revenue|sales volume)\b",re.I)
GEO = re.compile(r"\b(global|worldwide|domestic|United States|U\.S\.|North American?|European?|China|Chinese|Japan(?:ese)?|Korean?|Canadian|American)\b",re.I)
MEASURES = {
    "occupancy":r"(?:passenger |cruise |fleet |physical |portfolio |hotel |average )?occupancy(?: rate| level)?",
    "nim":r"(?:net interest margin|taxable.equivalent net interest margin)",
    "combined":r"(?:our )?combined ratio", "retention":r"(?:net dollar retention|net revenue retention|dollar.based net retention)(?: rate)?",
    "load":r"(?:passenger )?load factor", "util":r"(?:plant|factory|fleet|refinery|manufacturing capacity|rig) utilization(?: rate)?",
    "renewal":r"membership renewal rate","loss":r"net charge.off ratio","yield":r"net yield(?:s)?",
    "ships":r"(?:our fleet (?:consisted of|included)|we operated)", "adr":r"average daily (?:room )?rate",
}
NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
RATE_KPIS = set(MEASURES)-{"ships","adr","yield"}
VALUE_RE = re.compile(r"\b(?:"+"|".join(f"(?P<{k}>{v})" for k,v in MEASURES.items()) +
                      r")\s+(?:(?:was|were|of|is|averaged|totaled|totalled|reached|stood at|increased to|decreased to)\s+)?"
                      r"(?P<value>\$?"+NUMBER+r")\s*(?P<unit>%|percent\b|ships\b|vessels\b|USD\b)?",re.I)
YEAR = re.compile(r"\b(?:fiscal (?:year )?|in |during |for )(20\d{2})\b",re.I)
SENTENCES = re.compile(r"(?<=[!?;])\s+|(?<=[a-z0-9%)][.])\s+(?=[A-Z“])")
ROLE_WORDS = tuple({w for v in EXIT_WORDS.values() for w in [v.split()[0]]}|{"meter","cruise","transformer","membership warehouse","dialysis","water treatment","bitcoin"})
KPI_WORDS = ("occupancy","interest margin","combined ratio","retention","load factor","utilization","renewal rate","charge-off ratio","net yield","fleet consisted","we operated","daily room rate","daily rate")
QUALIFIER=r"(?:(?:only|an?|estimated|approximately|about|roughly|nearly|over|more than|less than|at least|up to|exceeds?|above)\s+)*"
OUR_SHARE=re.compile(r"\bour\s+(?P<prefix>[\w’' -]{0,52}?)\bmarket share\s*(?P<scope>[^%;]{0,130}?)\s+"
        r"(?:was|is|represented|stood at|rose to|increased to|fell to|decreased to)\s+(?P<qual>"+QUALIFIER+r")(?P<number>"+NUMBER+r")\s*%",re.I)
MARKET_WITH_SHARE=re.compile(r"\b(?:with|holding|capturing|representing|maintaining)\s+(?P<qual>"+QUALIFIER+r")(?P<number>"+NUMBER+r")\s*%\s+(?:total |global |estimated )?market share\b",re.I)
SHARE_RISK=re.compile(r"\b(?:our competitors?|our customers?|our investees?|potential(?:ly)?|we may|we could|if we|our goal|forecast|we intend|we plan|we expect|combined|collectively|market capitali[zs]ation|under licen[cs]e)\b",re.I)
MARKET_YEAR=re.compile(r"\b(?:at the end of |as of |at |in |on |during |for |year (?:ended|ending) )((?:[A-Z][a-z]{2,8}\.? (?:\d{1,2},? )?)?20\d{2})\b",re.I)
SPECIFIC_MARKET=re.compile(r"\b(?:deposits?|insured deposit|originations?|mirror[s]?|domestic RPK|insurance|new home sales|pizza|tobacco|vehicle|drilling|equipment rental|passenger|premium|restaurant|retail sales|capacity|units? sold|shipments?|drug sales|revenue|oilfield|semiconductor)\b",re.I)


def share_statements(blocks):
    found={}
    for block in blocks:
        if not isinstance(block,str) or "%" not in block or "market share" not in block.lower() or len(block)>32000:continue
        for quote in SENTENCES.split(block):
            if not 25<=len(quote)<=1150 or SHARE_RISK.search(quote):continue
            clean=quote.replace("U.S.","US").replace("U.K.","UK")
            m=OUR_SHARE.search(clean)
            if not m:
                m=MARKET_WITH_SHARE.search(clean)
                if not m or not re.search(r"\b(?:we (?:are|were|operate)|the company (?:is|continues)|our (?:company|business) is)\b",clean[:m.start()],re.I):continue
            if float(m["number"].replace(",",""))>100:continue
            suffix=clean[m.end():]
            after=re.match(r"\s+(?:of|in)\s+([^,.;()]{3,115})",suffix,re.I)
            if m.re is OUR_SHARE:
                market=(m["prefix"]+" "+re.sub(r"^\s*(?:of|in|for)\s+","",m["scope"],flags=re.I)).strip()
            else:market=""
            if not SPECIFIC_MARKET.search(market):
                prior=re.search(r"\b(?:within|in) (?:the )?([^,.;]{4,85}?)\s+(?:category|industry|market)\b",clean[:m.start()],re.I)
                if prior:market=prior[1]
                elif after:market=after[1]
                elif product:=re.search(r"\b(?:producer|supplier|provider) of (?:the )?([^,.;]{4,70}?)\s+(?:in|to|for)\b",clean[:m.start()],re.I):market=product[1]
            market=re.split(r"\s+(?:as of |in 20\d{2}|for (?:the )?year|based on |compared to |including )",market,maxsplit=1,flags=re.I)[0].strip()
            if not market or not SPECIFIC_MARKET.search(market) or len(market)>130:continue
            geo=GEO.search(clean)
            if not geo:geo=re.search(r"\b(?:US|UK|United States|[A-Z][a-z]+ County|[A-Z][A-Za-z]+(?:, [A-Z][A-Za-z]+)*(?:,? and [A-Z][A-Za-z]+)? counties)\b",clean)
            period=MARKET_YEAR.search(suffix) or MARKET_YEAR.search(clean[:m.start()])
            basis=SHARE_BASIS.search(clean) or re.search(r"\b(?:consumer spending|deposits?|gross originations?|premiums?|NIW|RPK|by revenue)\b",clean,re.I)
            q=m["qual"].lower()
            qualifier="미만 " if "less than" in q else "최소 " if "at least" in q else "최대 " if "up to" in q else "초과 " if re.search("over|more than|exceed|above",q) else "약 " if re.search("estimated|approximately|about|roughly|nearly",q) else ""
            found[quote]=dict(kind="share",key=market,value=qualifier+m["number"]+"%",scope=geo[0] if geo else "",basis=basis[0] if basis else "측정 기준 미명시",
                period=period[1] if period else "",quote=quote,structured=True)
    return list(found.values())


def dialysis_measures(cik,blocks):
    quantities=[]
    for block in blocks:
        if not isinstance(block,str) or "dialysis" not in block.lower():continue
        if cik=="927066":
            m=re.search(r"Total U\.S\. dialysis treatments for the (first|second|third|fourth) quarter of (20\d{2}) were (\d+(?:,\d{3})*)",block,re.I)
            if m:
                quarter=("first","second","third","fourth").index(m[1].lower())+1
                quantities.append(("dialysis_treatments",m[3]+"회",f"{m[2]} Q{quarter}","미국 투석 시술 건수",m[0]))
        elif cik=="1333141":
            m=re.search(r"As of ([A-Z][a-z]+ \d{1,2}, 20\d{2}), Fresenius Medical Care treated ([\d,]+) patients in ([\d,]+) dialysis clinics worldwide",block)
            if m:
                try:period=datetime.strptime(m[1],"%B %d, %Y").date().isoformat()
                except ValueError:continue
                quantities.extend((("dialysis_patients",m[2]+"명",period,"전 세계 치료 환자",m[0]),
                                   ("dialysis_clinics",m[3]+"곳",period,"전 세계 투석 클리닉",m[0])))
    return [dict(kind="kpi",key=key,value=value,period=period,basis=basis,quote=quote,provider=cik)
            for key,value,period,basis,quote in quantities]


def extract(record, blocks):
    """Only verbatim, attributable operating measures. A filing period is a locator, never an imputed metric date."""
    result={}
    kind=record["form"].split("/")[0]
    annual=kind in ANNUAL
    for block in blocks:
        if not isinstance(block,str) or not 15<len(block)<=32000:continue
        lower=block.lower()
        share="%" in lower and ("market" in lower or "industry" in lower)
        numeric=("%" in lower or any(k in lower for k in ("ships","vessels","$"))) and any(k in lower for k in KPI_WORDS)
        roles=annual and any(k in lower for k in ROLE_WORDS)
        exits="divested" in lower or "discontinued" in lower or "ceased operating" in lower or "completed the sale of" in lower
        if not (share or numeric or roles or exits):continue
        for sentence in SENTENCES.split(block):
            if not 15<len(sentence)<=1150:continue
            if re.search(r"\b(?:forward.looking|if we|we may|we could|we expect|we anticipate|expect(?:ed)? to|target(?:s|ing)? (?:of|for)|historically|in the future)\b",sentence,re.I):continue
            if roles and (m:=ROLE_PATTERN.search(sentence)):
                code,stage,_=BUSINESS[int(m.lastgroup[1:])]
                end=END_USE.search(sentence,m.end())
                result["role",code]=dict(kind="role",key=code,value=stage,quote=sentence,scope=end[1].strip() if end else "")
            if roles and (m:=SELF_PATTERN.search(sentence)):
                code,stage,_=BUSINESS_EXPRESSIONS[int(m.lastgroup[1:])]
                result["role",code]=dict(kind="role",key=code,value=stage,quote=sentence,scope="")
            if exits and (m:=EXIT_PATTERN.search(sentence)):
                for code,word in EXIT_WORDS.items():
                    if word in m["product"].lower() and "portion" not in m["product"].lower():
                        result["exit",code]=dict(kind="exit",key=code,value="",quote=sentence)
            if share and (m:=SHARE.search(sentence)):
                market=m[2].strip()
                if not re.search(r"\bmarket\b|\bindustry\b",market,re.I) or float(m[1])>100:continue
                basis=SHARE_BASIS.search(market)
                geo=GEO.search(market)
                year=YEAR.search(sentence)
                result["share",sentence]=dict(kind="share",key=market,value=m[1]+"%",scope=geo[0] if geo else "",
                     basis=basis[0] if basis else "공시 문장에 측정 기준 미명시",period=year[1] if year else "",quote=sentence)
            if not numeric:continue
            for m in VALUE_RE.finditer(sentence):
                key=next(k for k in MEASURES if m[k])
                val=m["value"]; unit=(m["unit"] or "").lower()
                if key in RATE_KPIS and (unit not in {"percent","%"} or float(val.replace(",","").strip("$"))>150):continue
                if key=="ships" and unit not in {"ships","vessels"}:continue
                if key=="adr" and not (val.startswith("$") or unit=="usd"):continue
                if key=="yield":continue  # A level per berth and percentage growth are different measures.
                # Preserve segment, comparative periods and qualifiers in the source sentence.
                result["kpi",key,sentence]=dict(kind="kpi",key=key,value=val+("%" if unit in {"percent","%"} else " "+unit if unit else ""),
                    quote=sentence,period="",basis="공시 문장 기준 · 비교기간·사업범위는 원문 참조")
    for r in share_statements(blocks):result["share",r["quote"]]=r
    cik=str(record.get("cik",""))
    if cik in DIALYSIS_PROVIDERS:
        for r in dialysis_measures(cik,blocks):result["kpi",r["key"],r["quote"]]=r
    return list(result.values())


def connection(data):
    db=sqlite3.connect(Path(data)/"sector_evidence.sqlite3",timeout=45)
    db.executescript("""PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS documents(url TEXT PRIMARY KEY,cik TEXT NOT NULL,filed TEXT NOT NULL,period TEXT,form TEXT,version INTEGER,signals TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS issuer_documents ON documents(cik,filed);""")
    return db


def extract_document(data, record, blocks, url):
    first,last=bounds()
    if not record.get("filed") or not first<=record["filed"]<=last:return
    db=connection(data)
    try:
        if db.execute("SELECT 1 FROM documents WHERE url=? AND version=?",(url,VERSION)).fetchone():return
        rows=extract(record,blocks)
        with db:db.execute("INSERT OR REPLACE INTO documents VALUES(?,?,?,?,?,?,?)",(url,record["cik"],record["filed"],record.get("period",""),record["form"],VERSION,json.dumps(rows,ensure_ascii=False)))
    finally:db.close()


def signals(data,cik,asof):
    path=Path(data)/"sector_evidence.sqlite3"
    if not path.is_file():return []
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=10)
    try:
        return [{**r,"source":url,"filed":day,"filing_period":period} for url,day,period,encoded in db.execute(
            "SELECT url,filed,period,signals FROM documents WHERE cik=? AND filed BETWEEN ? AND ? AND signals!='[]' ORDER BY filed DESC,url",
            (cik,window_start(asof),asof.isoformat())) for r in json.loads(encoded)]
    finally:db.close()


def measures(code):
    matches=[]
    for row in catalog():
        depths=[p.count(".")+1 for p in row["prefix"].split(",") if code==p or code.startswith(p+".")]
        if depths:matches.append((max(depths),row))
    if not matches:return [r for r in catalog() if r["prefix"]=="*"]
    depth=max(d for d,_ in matches)
    return [r for d,r in sorted(matches,key=lambda m:-m[0]) if d>=max(1,depth-1)]


def _share(row):
    market=row["key"]
    quote=row["quote"]; value=row["value"]
    number=re.search(NUMBER,value)
    point=re.search(r"(?<![\d.])"+re.escape(number[0])+r"\s*%",quote) if number else None
    period=""
    if point:
        before=list(MARKET_YEAR.finditer(quote[:point.start()]))
        following=re.split(r"\b(?:as compared|compared|versus|while|vs\.?|up from|down from|compares|in contrast)\b",quote[point.end():],maxsplit=1,flags=re.I)[0]
        after=MARKET_YEAR.search(following)
        period=after[1] if after else before[-1][1] if before else ""
    group=re.search(r"\bin ((?:[A-Z][A-Za-z-]+[ ,]+){1,15}(?:and )?(?:[A-Z][A-Za-z-]+ ){1,4}(?:County|counties))\b",quote)
    geography=group[1] if group else row.get("scope") or ""
    if row.get("structured"):
        return dict(market=" ".join(market.split()),geography=geography or "지역 미명시",period=period or "측정 기간 미명시",
                    basis=row["basis"],value=value,source=row["source"],filed=row["filed"],quote=quote)
    if (len(market.strip())<9 or re.search(r"market (?:capitali[sz]ation|value of our)|marketable securities|marketing|market share in U$|\bunder licen[cs]e\b",market,re.I)
        or re.search(r"\b(?:our customers?|our investees?) (?:held?|accounted)",row["quote"],re.I)):
        return None
    market=re.split(r",|\s+(?:and approximately |as of |while |which |according to )",market,maxsplit=1,flags=re.I)[0]
    if not re.search(r"\b(?:market|industry)\b",market,re.I):return None
    basis=row.get("basis","")
    if "deposit market" in market.lower():basis="지역 예금 잔액"
    elif "rpk market" in market.lower():basis="유상여객킬로미터(RPK)"
    if not geography and (county:=re.search(r"\b(?:[A-Z][a-z]+ ){1,3}County\b",quote)):geography=county[0]
    if point and re.search(r"(?:approximately|about|roughly|estimated)\s*$",quote[:point.start()],re.I):value="약 "+value
    return dict(market=market,period=period or "측정 기간 미명시",geography=geography or "지역 미명시",basis=basis,value=value,
                source=row["source"],filed=row["filed"],quote=quote)


def market_shares(row):
    primary=_share(row)
    if not primary:return []
    quote=row["quote"]
    counties=list(re.finditer(r"(\d+(?:\.\d+)?)% of the FDIC[- ]insured deposit market share in ([A-Z][A-Za-z .'-]+? County)\b",quote))
    if counties and re.search(r"\bwe had\b",quote,re.I):
        return [dict(primary,market="FDIC 보험가입 금융기관의 지점예금",geography=m[2],basis="지역별 지점 예금 잔액",value=m[1]+"%")
                for m in counties if float(m[1])<=100]
    if "gross gaming revenue" in quote.lower() and re.search(r"\bwe had\b",quote,re.I):
        markets=list(re.finditer(r"(approximately )?(\d+(?:\.\d+)?)% share of the (online sports betting|iGaming) market in ((?:the )?states where [\w -]+? was live)",quote,re.I))
        if markets:
            return [dict(primary,market=m[3],geography=m[4],basis="총게임매출(GGR)",value=("약 " if m[1] else "")+m[2]+"%")
                    for m in markets if float(m[2])<=100]
    return [primary]


def _observation(row):
    quote=row["quote"]; key=row["key"]
    if key.startswith("dialysis_"):
        if any(r["key"]==key and r["value"]==row["value"] and r["period"]==row["period"]
               for r in dialysis_measures(row.get("provider"),[quote])):
            return {k:row[k] for k in ("value","period","source","basis","quote","filed")}
        return None
    if key not in MEASURES:return None
    hit=next((m for m in VALUE_RE.finditer(quote) if m[key]),None)
    if not hit:return None
    value=hit["value"]; unit=(hit["unit"] or "").lower()
    formatted=value+("%" if unit in {"percent","%"} else " "+unit if unit else "")
    if formatted!=row["value"]:return None
    before=quote[max(0,hit.start()-85):hit.start()]
    phrase=quote[hit.end(key):hit.start("value")].lower().strip()
    if key!="ships" and (not phrase or phrase=="of" and not re.search(r"\b(?:reported|had|achieved|recorded|posted)\s+(?:(?:a|an|average|portfolio|consolidated|fleet|physical)\s+){0,3}$",before,re.I)):
        return None
    if re.search(r"\b(?:target|projected|expected|could|should|assuming|forecast|increase in|decrease in|change in|decline in|minimum|required|when|until)\b",before,re.I):return None
    time=re.search(r"\b(?:for (?:the )?(?:(?:three|six|nine|twelve|3|6|9|12) months?|quarter|year) (?:ended|ending)|as of|at)\s+([A-Za-z]{3,9}\.?\s+\d{1,2},?\s+20\d{2})",quote[hit.end():],re.I)
    return dict(value=row["value"],period=time[0] if time else row.get("period") or "측정 기간은 원문 참조",source=row["source"],
                basis=row["basis"],quote=quote,filed=row["filed"])


def named_competitors(data,cik,asof):
    """Include the issuer's wording when a named company has no confirmed exchange ticker."""
    from peer_passages import NEGATED, NON_RIVAL
    path=Path(data)/"filing_research.sqlite3"
    if not path.is_file():return []
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=10)
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_passages'").fetchone():return []
        results={}
        for day,url,named in db.execute("""SELECT f.filed,f.url,p.named FROM peer_passages p JOIN filings f USING(accession)
            WHERE f.cik=? AND f.filed BETWEEN ? AND ? AND p.named!='[]' ORDER BY f.filed DESC""",(cik,*bounds(asof))):
            for quote,tail in json.loads(named):
                if NEGATED.search(quote) or NON_RIVAL.search(quote):continue
                if not re.search(r"\b[A-Z][a-zA-Z&-]{2,}(?:,?\s+(?:Inc\.|Corp\.|Corporation|Ltd\.|Limited|Group|Holdings|plc|AG|GmbH|Co\.|Therapeutics\b|Pharma(?:ceuticals)?\b|Life Sciences\b))|\b[A-Z]{2,6}\b\s*(?:,| and )\s*[A-Z]",tail):continue
                key=tuple(re.findall(r"\w+",quote.casefold()))
                results.setdefault(key,dict(quote=quote,source=url,filed=day,basis="발행사가 사업보고서에서 지목한 경쟁사"))
        return list(results.values())
    finally:db.close()


def current_role(row):
    """Keep leasing-as-lessor and underwriting separate from use and brokerage."""
    if row["key"]=="IND.LOG.RAIL.LEASE":
        return bool(re.search(r"lease fleets?|leasing services|rail ?cars to (?:third.parties|customers|shippers|railroads|railways|operators|lessees)",row["quote"],re.I))
    if row["key"].startswith("FIN.INS.PC."):
        return bool(re.search(r"\b(?:underwrite|write)\b[^.;]{0,60}(?:surety|workers)|our surety insurance operations, where we guarantee|our insurance operations consist of [^.;]{1,70}surety|our workers[’']? compensation insurance (?:business|segment) (?:writes|underwrites)",row["quote"],re.I))
    return True


def _references(data,cik,asof):
    """Read reviewed primary-source table cells only while their source and release date match the issuer's saved evidence."""
    path=Path(data)/str(cik)/"research-supplement.json"
    if not path.exists():return [],[]
    entries={r["id"]:r for r in json.loads(path.read_bytes()) if r.get("published") and window_start(asof)<=r["published"]<=asof.isoformat()}
    share=[]; observed=[]
    if (r:=entries.get("CCL-k")) and cik=="815097" and "272,460" in r["text"] and "764,310" in r["text"]:
        for year,num,den in ((2025,272460,764310),(2024,269970,733010)):
            if f"{num:,}" not in r["text"] or f"{den:,}" not in r["text"]:continue
            share.append(dict(market="해양 크루즈 선복",geography="세계",period=f"{year}년 말",basis="객실당 2명 기준 선석 수",value=f"{100*num/den:.1f}%",
                filed=r["published"],source=r["url"],quote=f"카니발 {num:,}선석 / 전 세계 {den:,}선석. {r['locator']}"))
    if (r:=entries.get("CCL-r")) and cik=="815097" and "111.8%" in r["text"] and "+2.4%" in r["text"]:
        for key,val,basis in (("occupancy","111.8%","객실당 표준 2인 기준"),("yield","+2.4%","가용 선석일당 순수익 · 고정환율 전년 동기 대비")):
            observed.append(dict(key=key,value=val,basis=basis,period="2026-08-31 분기",filed=r["published"],source=r["url"],quote=r["text"]))
    if (r:=entries.get("AXTI-ITRI-2026")) and cik=="1051627" and "35%" in r["text"] and "capacity" in r["text"]:
        share.append(dict(market="InP 기판 생산능력",geography="세계",period="조사 기준일 미명시",basis="ITRI 발표 도표의 업체별 생산능력 추정",value="약 35%",
             source=r["url"],filed=r["published"],quote=r["text"].split("원문 발췌")[0].strip()))
    return share,observed


def _filing_dates(data,cik):
    path=Path(data)/"sector_evidence.sqlite3"
    if not path.is_file():return {}
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=10)
    try:return dict(db.execute("SELECT url,filed FROM documents WHERE cik=?",(cik,)))
    finally:db.close()


def _operating(data,ticker,cik,asof,history,filed):
    from industry_analysis import csv_rows
    stock={}
    for r in history:
        if r["kind"]!="kpi":continue
        if (item:=_observation(r)) is not None:stock.setdefault(r["key"],[]).append(item)
    for r in csv_rows(Path(data)/"sector_kpis.csv"):
        if ticker!=r["ticker"] or not window_start(asof)<=r["period"]<=asof.isoformat():continue
        announced=filed.get(r["source"],"")
        if announced>asof.isoformat() or not announced and asof.isoformat()<bounds()[1]:continue
        key={"tce":"tce","net_interest_margin":"nim","net_interest_margin_fte":"nim"}.get(r["metric"],r["metric"])
        stock.setdefault(key,[]).append(dict(value=f"{float(r['value']):,g} {r['unit']}",period=r["period"],basis=r["basis"],source=r["source"],quote=r["basis"],filed=announced))
    for r in bank_histories(data).get(cik or ticker,()):
        available=r.get("available","")
        if (available>asof.isoformat() or not available and asof.isoformat()<bounds()[1]
            or not window_start(asof)<=r["period"]<=asof.isoformat()):continue
        for key,item in bank_measures(r):stock.setdefault(key,[]).append(item)
    return stock


@lru_cache(maxsize=2)
def _banks(files):
    from industry_analysis import csv_rows
    records={}
    for path,_ in files:
        for r in csv_rows(path):
            identity=r["cert"],r["period"]
            records[identity]={**records.get(identity,{}),**r}
    grouped={}
    for r in records.values():grouped.setdefault(r["cik"] or r["ticker"],[]).append(r)
    return grouped


def bank_histories(data):
    paths=(Path(data)/"fdic_sector_history.csv",Path(data)/"fdic_profiles.csv")
    return _banks(tuple((p,p.stat().st_mtime_ns) for p in paths if p.is_file()))


@lru_cache(maxsize=2)
def _deposit_rows(path,stamp):
    from industry_analysis import csv_rows
    by_issuer={}
    for r in csv_rows(path):
        by_issuer.setdefault(r["cik"] or r["ticker"],[]).append(r)
    return by_issuer


def deposit_shares(data,issuer,asof):
    path=Path(data)/"fdic_deposit_shares.csv"
    if not path.is_file():return []
    first,last=bounds(asof); result=[]
    for r in _deposit_rows(path,path.stat().st_mtime_ns).get(issuer,[]):
        if not first<=r["period"]<=last or r["filed"]>last:continue
        numerator,denominator=int(r["numerator"]),int(r["denominator"])
        if not denominator or not 0<=numerator<=denominator:continue
        percent=100*numerator/denominator
        value="<0.0001%" if 0<percent<.00005 else f"{percent:.4f}".rstrip("0").rstrip(".")+"%"
        market="FDIC 조사 대상 지점예금"; area="전체 조사 지점" if r["area"]=="ALL" else "미국 "+r["area"]+" 주 지점"
        result.append(dict(market=market,geography=area,area=r["area"],period=r["period"],filed=r["filed"],basis="은행법인 단독 · 지점 소재지별 예금 잔액",
            source=r["source"],denominator_source=r["denominator_source"],value=value,
            quote=f"{r['bank']} (FDIC CERT {r['cert']}) 예금 {numerator:,}천 USD / {area} 전체 보험가입 기관 예금 {denominator:,}천 USD"))
    return sorted(result,key=lambda r:(r["period"],r["area"]=="ALL"),reverse=True)


def bank_measures(row):
    from industry_analysis import BANK_LOANS
    base=dict(period=row["period"],source=row["source"],filed=row.get("available",""),basis="FDIC 신고 은행 단독 · "+row["bank"])
    if row.get("net_interest_margin_fdic"):
        yield "nim",dict(base,value=f"{float(row['net_interest_margin_fdic']):.2f}%",quote="FDIC NIMY · 연초 이후 연율화 기준")
    for field in BANK_LOANS:
        if row.get(field):
            yield "loan_"+field,dict(base,value=f"{100*float(row[field]):.2f}%",quote=f"{field} / LNLSGR · 총대출·리스 대비 잔액")


def relevant_measure(code,key,obs):
    quote=obs.get("quote","")
    if key=="occupancy":
        if code.startswith("CONS.HOSP."):
            return bool(re.search(r"passenger|berth|cruise|stateroom|승객|탑승률|크루즈",quote,re.I))
        if code.startswith("REAL."):
            return bool(re.search(r"propert|lease|rental|tenant|occupie[ds] (?:units|space)|same.store|apartments?",quote,re.I))
    if key=="util" and code.startswith("SEMI."):
        return bool(re.search(r"wafer|substrate|semiconductor|fab(?:rication|s?\b)|기판",quote,re.I))
    return True


def _observation_date(row):
    ends=re.findall(r"\b\d{4}-\d{2}-\d{2}\b",row.get("period",""))
    released=row.get("filed") or ""
    return (ends[-1] if ends else released,released)


def _rows(markets,observed):
    result=[]; seen=set()
    for market in markets:
        code=market["code"]
        for setting in measures(code):
            key=setting["key"]
            if (code,key) in seen:continue
            seen.add((code,key))
            latest={}
            for obs in observed.get(key,()):
                if obs.get("code") and obs["code"]!=code:continue
                if not relevant_measure(code,key,obs):continue
                identity=(obs["value"],obs["period"],obs.get("quote"),obs.get("ticker",""))
                if identity not in latest:latest[identity]=obs
            observations=sorted(latest.values(),key=_observation_date,reverse=True)
            coverage=("전 업종 공통" if setting["prefix"]=="*" else "해당 세부 사업" if code in setting["prefix"].split(",") else "상위 업종 공통")
            result.append(dict(code=code,business=market.get("label") or market.get("name_ko") or market.get("detail") or code,metric=setting["metric"],key=key,
                why=setting["why"],frequency=setting["frequency"],source=market.get("source") or "",source_label=setting["locator"],
                evidence=market.get("quote") or "",match_level=coverage,basis=coverage+(" · 관측값 원문에 사업부·측정 범위 표시" if observations else " · 공시 수치 검토 대기"),
                observations=observations))
    return result


def for_company(data,ticker,cik,businesses=None,asof=None):
    from industry_roles import by_issuer
    from industry_analysis import csv_rows,company_markets
    asof=date.fromisoformat(bounds(asof)[1])
    history=signals(data,cik,asof)
    if businesses is None:
        graph=Path(data).parent/".local"/"folio.sqlite3"
        businesses=company_markets(graph,ticker,cik,data)[3] if graph.is_file() else by_issuer(data).get(cik,())
    valid=[r for r in businesses if r.get("date") and window_start(asof)<=r["date"]<=asof.isoformat()]
    deep=[r for r in valid if r["code"].split(".")[0] not in {"SIC","NQ"}]
    markets=deep or valid[:1] or [dict(code="*",label="세부 사업 검토 대기",source="",quote="")]
    filed=_filing_dates(data,cik)
    stock=_operating(data,ticker,cik,asof,history,filed)
    path=Path(data)/"filing_research.sqlite3"
    if any(r["code"].startswith("HEALTH.DRUG") for r in deep) and path.is_file():
        db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=10)
        try:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='clinical_programs'").fetchone():
                # The clinical table also uses 'ended' when an entry disappears.
                for stage,code,url,day,period in db.execute("""SELECT p.stage,p.code,f.url,f.filed,f.period FROM clinical_programs p
                    JOIN filings f USING(accession) WHERE f.cik=? AND f.filed BETWEEN ? AND ? AND p.stage NOT IN ('','ended')
                    ORDER BY f.filed DESC""",(cik,window_start(asof),asof.isoformat())):
                    stock.setdefault("clinical",[]).append(dict(code=code,value=stage,period=period or day,filed=day,source=url,basis="공시 당시 이 적응증의 개발 단계",quote=stage))
        finally:db.close()
    if any(r["code"].startswith("SEMI.MAT.WAFER") for r in deep):
        for r in csv_rows(Path(data)/str(cik)/"segments.csv"):
            if not r["source"] or "substrate" not in r["name"].lower() or not r.get("pct"):continue
            end=re.findall(r"\d{4}-\d{2}-\d{2}",r["period"])
            if not end or not window_start(asof)<=end[-1]<=asof.isoformat():continue
            announced=filed.get(r["source"],"")
            if announced>asof.isoformat() or not announced and asof.isoformat()<bounds()[1]:continue
            stock.setdefault("substrate",[]).append(dict(code="SEMI.MAT.WAFER",value=f"{float(r['pct']):.2f}%",period=r["period"],filed=announced,source=r["source"],
                basis="연결매출 대비 공시 부문 전체 비중 · 제품별 배분 미공개",quote=r["name"]))
    shares,curated=_references(data,cik,asof)
    for r in curated:stock.setdefault(r["key"],[]).insert(0,r)
    for point in deposit_shares(data,cik or ticker,asof):
        shares.append(point)
        stock.setdefault("bank_deposit_share",[]).append(dict(point,basis=point["geography"]+" · "+point["basis"]))
    seen={(r["source"],r["quote"]) for r in shares}
    for r in history:
        if r["kind"]!="share" or (r["source"],r["quote"]) in seen:continue
        shares.extend(market_shares(r));seen.add((r["source"],r["quote"]))
    watches=_rows(markets,stock)
    for market in deep:
        announced=filed.get(market.get("weight_source",""),"")
        if (market.get("weight") is None or not market.get("weight_period") or not market.get("weight_source")
            or announced>asof.isoformat() or not announced and asof.isoformat()<bounds()[1]):continue
        label=market.get("label") or market.get("detail") or market["code"]
        watches.append(dict(code=market["code"],business=label,key="segment_sales_share",metric=label+" 매출 비중",
            why="발행사의 공시 매출 구성을 보면 이 사업의 수요 변화가 연결 실적에 미칠 수 있는 규모를 가늠할 수 있다.",
            frequency="사업부 매출 공시 때",source=market["weight_source"],source_label="제품·사업부별 매출",
            evidence=market.get("quote",""),basis="발행사 공시 매출 구성",observations=[dict(value=f"{float(market['weight']):.2f}%",
                period=market["weight_period"],source=market["weight_source"],basis="회사 전체 매출 대비 해당 사업 비중",quote=market.get("weight_quote",""),filed=announced)]))
    return {"sector_watch":watches,"market_share_evidence":shares,"competition_disclosures":named_competitors(data,cik,asof)}


def for_industry(data,code,term,rows):
    from industry_analysis import csv_rows
    source=next((r.get("source") for r in rows if r.get("source")),"")
    issuers={r["cik"] or r["ticker"]:r["ticker"] for r in reversed(rows)}
    symbols=set(issuers.values())
    keys={r["key"] for r in measures(code)}
    observed={}; shares={}; first,last=bounds()
    def add_share(symbol,item):
        # These are distinct markets disclosed by member companies. Never pool them into an industry percentage.
        measured=re.search(r"\b(?:19|20)\d{2}(?:-\d{2}-\d{2})?",item["period"])
        rank=(measured[0] if measured else "",item["filed"])
        key=(symbol,item["market"],item["geography"],item["basis"],bool(measured))
        if key not in shares or rank>shares[key][0]:shares[key]=rank,dict(item,ticker=symbol)
    def add(key,ticker,item):
        if key not in keys or not relevant_measure(code,key,item):return
        points=observed.setdefault(key,{})
        old=points.get(ticker)
        if old is None or _observation_date(item)>_observation_date(old):
            points[ticker]=dict(item,ticker=ticker)
    path=Path(data)/"sector_evidence.sqlite3"
    if issuers and path.is_file():
        db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=10)
        try:
            for cik,url,day,encoded in db.execute("""SELECT cik,url,filed,signals FROM documents
                    WHERE cik IN (SELECT value FROM json_each(?)) AND filed BETWEEN ? AND ? AND signals!='[]'""",
                    (json.dumps(list(issuers)),first,last)):
                for r in json.loads(encoded):
                    if r["kind"]=="kpi" and (item:=_observation(dict(r,source=url,filed=day))):add(r["key"],issuers[cik],item)
                    if r["kind"]=="share":
                        for item in market_shares(dict(r,source=url,filed=day)):add_share(issuers[cik],item)
        finally:db.close()
    for r in csv_rows(Path(data)/"sector_kpis.csv"):
        if r["ticker"] in symbols and first<=r["period"]<=last:
            key={"net_interest_margin":"nim","net_interest_margin_fte":"nim"}.get(r["metric"],r["metric"])
            add(key,r["ticker"],dict(value=f"{float(r['value']):,g} {r['unit']}",period=r["period"],source=r["source"],basis=r["basis"],quote=r["basis"]))
    if "nim" in keys or any(k.startswith("loan_") for k in keys):
        banks=bank_histories(data)
        for issuer,symbol in issuers.items():
            for r in banks.get(issuer,()):
                if first<=r["period"]<=last:
                    for key,item in bank_measures(r):add(key,symbol,item)
    if "bank_deposit_share" in keys:
        for issuer,symbol in issuers.items():
            for r in deposit_shares(data,issuer,date.fromisoformat(last)):
                add_share(symbol,r)
                if r["area"]=="ALL":add("bank_deposit_share",symbol,r)
    for issuer in {"815097","1051627"} & issuers.keys():
        reported,points=_references(data,issuer,date.fromisoformat(last))
        for r in reported:add_share(issuers[issuer],r)
        for r in points:add(r["key"],issuers[issuer],r)
    return dict(sector_watch=_rows([dict(code=code,label=term["name_ko"],source=source)],{k:list(v.values()) for k,v in observed.items()}),
                market_share_evidence=[shares[key][1] for key in sorted(shares)])
