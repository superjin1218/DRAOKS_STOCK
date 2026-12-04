"""Industry exposures and source-dated observations. Contract identity survives CSV round trips."""
import csv
import json
import math
import re
import sqlite3
from collections import Counter
from datetime import date
from functools import lru_cache
from pathlib import Path

REFERENCE = Path(__file__).resolve().parent / "data"


def reference(name):
    with (REFERENCE / ("indicator_" + name + ".psv")).open(encoding="utf8", newline="") as stream:
        return {r["id"]: r for r in csv.DictReader(stream, delimiter="|")}


PROVIDERS = reference("providers")
CATALOG = reference("catalog")
PROFILES = reference("profiles")
ORE_SERIES={"GOLD":"gold","SILVER":"silver","COPPER":"copper hg","AL":"al alumina bauxite","RARE":"ndpr ndoxide dyoxide tb4o7",
            "RARE.LIGHT":"ndpr ndoxide","RARE.HEAVY":"dyoxide tb4o7","LI":"li2co3","URANIUM":"u3o8","NICKEL":"nickel",
            "ZINC":"zinc","PGM":"platinum palladium","IRON":"iron","COBALT":"cobaltus","MANG":"mnore","TITANIUM":"rutile",
            "VANADIUM":"v2o5","GRAPHITE":"flakegraphite","ANTIMONY":"antimony","NIOBIUM":"niobium","TIN":"tin","LEAD":"leadna",
            "TUNGSTEN":"tungsten","POTASH":"mop","PHOS":"phosrock","MOLY":"moly","ZR":"zircon","BR":"bromine",
            "BORON":"borate","STEEL":"steelmills","SI":"siliconmetal","LIME":"quicklime","SAND":"industrialsand",
            "SALT":"rocksalt","SCANDIUM":"scandium"}
for family,series in ORE_SERIES.items():
    common="power gas fuel equipment caporders materials bdi scwest manufacturing industry construction inventory capacity wages usd long short spread baa ppi inflation coal"
    PROFILES["mineral_"+family]=dict(series=series+" "+common,label=CATALOG[series.split()[0]]["name"])
PILOTS = {"MU": "memory", "AXTI": "substrate", "LRCX": "fabtool", "KLAC": "fabtool", "AMAT": "fabtool",
          "ASML": "fabtool", "FSLR": "solar", "ENPH": "solar", "SEDG": "solar", "CSIQ": "solar",
          "EQIX": "dc", "EWBC": "bank", "SBLK": "shipping", "ANDE": "agri"}
RULES = [
    ("spac", r"blank check|기업인수목적|acquisition corp|acquisition co[ .]"),
    ("memory", r"DRAM|NAND|메모리 반도체"), ("substrate", r"compound semiconductor substrate|화합물.*기판"),
    ("fabtool", r"lithography|deposition|etch equipment|semiconductor equipment|반도체.*장비|반도체.*노광"),
    ("solar", r"solar|photovoltaic|태양광"), ("dc", r"data center real estate|데이터센터.*리츠"),
    ("shipping", r"marine transportation|dry bulk|container shipping|tanker shipping|건화물"), ("bank", r"\bbanks?\b|savings institution|상업은행"),
    ("agri", r"farming|agricultural chemical|grain|곡물"), ("property", r"real estate|building operator|부동산"),
    ("insurance", r"insur|보험"), ("chip", r"semiconductor|반도체"), ("chem", r"chemical|plastic|화학"),
    ("medtech", r"instruments|apparatus|diagnostic|medical elec|ophthalmic|의료기기"),
    ("biopharma", r"biotech|pharma|medicinal|신약|바이오"), ("health", r"health|hospital|nursing|medical"),
    ("energy", r"oil|gas production|oilfield|coal mining"), ("utility", r"utilit|water supply|power generation"),
    ("autos", r"\bauto(?:motive|mobiles?|s)?\b|motor vehicle"), ("aero", r"aerospace|military|ordnance"),
    ("transport", r"freight|railroad|transportation|trucking"), ("telecom", r"telecom|communications equipment"),
    ("software", r"software|edp services|소프트웨어|클라우드 플랫폼"), ("electronics", r"electronic|computer|electrical product|스마트폰|개인용 컴퓨터|웨어러블|태블릿"),
    ("building", r"building material|building product|homebuilding|contractor|construction"),
    ("metals", r"mining|steel|metals?|aluminum|forest product"), ("food", r"food|restaurant|beverage|meat|tobacco"),
    ("media", r"advertis|broadcast|entertainment|publishing|recreation"), ("travel", r"resort|hotel|airline|passenger air|air passenger"),
    ("finance", r"finance|investment|financial|broker"), ("retail", r"store|retail|apparel|clothing|wholesale"),
    ("industrial", r"industr|machin|fabricat|manufactur|packaging|equipment")]
SECTORS = {"Finance":"finance","Technology":"software","Consumer Discretionary":"retail","Real Estate":"property",
           "Health Care":"health","Energy":"energy","Industrials":"industrial","Utilities":"utility",
           "Basic Materials":"metals","Consumer Staples":"food","Telecommunications":"telecom"}
PREFIXES = {"SEMI.FAB.DRAM":"memory","SEMI.FAB.NAND":"memory","SEMI.EQ":"fabtool","SEMI.MAT.WAFER.INP":"substrate",
            "SEMI.MAT.WAFER.GAAS":"substrate","SEMI.MAT.WAFER.GE":"substrate","SEMI":"chip",
            "TECH.DEV":"electronics","TECH.INFRA":"electronics","TECH.NET":"telecom","SOFT":"software","MEDIA":"media",
            "HEALTH.DRUG":"biopharma","HEALTH.DEV":"medtech","HEALTH.DIAG":"medtech","HEALTH":"health",
            "FIN.BANK":"bank","FIN.INS":"insurance","FIN":"finance","IND.LOG.BULK":"shipping","IND.LOG":"transport",
            "IND.AERO":"aero","IND":"industrial","CONS.EV":"autos","CONS.FOOD":"food","CONS.HOSP":"travel","CONS":"retail",
            "ENER.SOL":"solar","ENER.UTIL":"utility","ENER":"energy","MAT.CHEM":"chem","MAT":"metals","REAL":"property","TEL":"telecom"}

# Direction describes the named channel, not a prediction of the share price.
CHANNELS = {
 "computeprice":("GPU 서비스 단가","혼합","공개 인스턴스 요금은 경쟁사의 가격과 계약 갱신 여건을 비교하는 기준입니다. 장기 예약의 실현 단가와 다를 수 있습니다.","동시~계약 갱신"),
 "funding":("조달비용","상승","차입·차환 시 이자 부담이 커집니다.","1~4분기"),
 "cashrate":("현금 운용수익","상승","단기 예치금과 유동자산의 재투자수익률에 반영됩니다.","0~1분기"),
 "discount":("자본비용","상승","장기 현금흐름에 적용하는 할인율의 기준이 올라갑니다.","동시"),
 "bankmargin":("자산·부채 재가격","혼합","자산·예금의 금리 재설정 시차에 따라 순이자마진이 달라집니다.","1~4분기"),
 "credit":("신용위험 프리미엄","상승","위험 채무의 조달 프리미엄을 점검하는 기준입니다.","동시~2분기"),
 "creditvolume":("대출 수요","혼합","대출 잔액은 고객의 신용 수요와 은행의 대출 공급을 함께 반영합니다.","0~2분기"),
 "liquidity":("시장 유동성","혼합","예금·신용의 가용성과 자산가격 여건을 점검합니다.","1~4분기"),
 "fx":("환산·거래 환율","혼합","매출 지역과 원가 통화, 헤지 포지션에 따라 환산 효과가 달라집니다.","0~2분기"),
 "inflation":("가격·비용","혼합","가격 전가 속도와 매입·인건비의 시차가 실질 마진을 좌우합니다.","1~4분기"),
 "cost":("투입 단가","상승","생산 및 조달 과정에 드는 단가 부담이 늘어날 수 있습니다.","1~2분기"),
 "labor":("인건비","상승","인력 유지와 하청 계약의 단가 부담으로 이어질 수 있습니다.","1~4분기"),
 "demand":("최종 수요","상승","가계·거래처의 지출 여력을 통해 판매량에 영향을 줍니다.","0~2분기"),
 "distress":("차주·고객 위험","상승","상환 및 구매 여력이 약해져 부실·수요 둔화 가능성이 커집니다.","1~4분기"),
 "output":("산업 활동","상승","고객 가동률과 생산 활동을 통해 발주 수요에 영향을 줍니다.","0~2분기"),
 "capex":("설비 투자","상승","기업 고객의 설비 투자와 관련 수요가 증가할 수 있습니다.","1~4분기"),
 "orders":("산업 발주","상승","신규 주문과 미출하 주문은 후행 생산·납품의 수요 단서입니다.","1~3분기"),
 "stock":("재고 조정","혼합","판매 대비 재고가 높으면 향후 주문 축소나 할인 가능성이 있습니다.","1~2분기"),
 "building":("건설 수요","상승","신규 착공·허가·건설 활동이 공사 및 자재 수요로 이어집니다.","1~4분기"),
 "careprice":("의료 서비스·제품 가격","혼합","치료비와 지급자 보상 환경에 영향을 줍니다.","1~4분기"),
 "caredemand":("의료 수요","상승","환자 서비스와 조달시장의 규모를 가늠합니다.","1~4분기"),
 "freightcost":("운송비","상승","배송·물류 서비스의 비용 부담으로 이어질 수 있습니다.","0~2분기"),
 "retailprice":("소비자가격","혼합","판매단가 상승과 소비자의 수량 조정이 함께 작용합니다.","0~2분기"),
 "vol":("시장 변동성","상승","헤지 비용과 위험 프리미엄에 영향을 줍니다.","동시"),
 "risk":("시장 평가","혼합","자금 조달 및 상장 비교기업 평가 환경의 척도입니다.","동시"),
 "energy":("에너지 가격","혼합","에너지 판매 수입 또는 연료·전력 원가에 반영됩니다.","0~2분기"),
 "material":("원재료 가격","혼합","원료 공급자의 매출과 구매자의 제품원가에 반대 방향으로 작용합니다.","0~2분기"),
 "crop":("곡물 가격","혼합","매입·가공·판매 가격과 재고·헤지 손익에 영향을 줍니다.","0~2분기"),
 "property":("담보·자산가치","상승","주택 담보 및 거래 가격의 기준이 올라갑니다.","1~4분기"),
 "mortgage":("주택 금융비용","상승","주택 구매자의 이자·원리금 상환 부담이 증가합니다.","1~3분기"),
 "rent":("임대 단가","상승","계약 갱신 때 임대수입 또는 점유비용에 반영됩니다.","1~4분기"),
 "vacancy":("임대 가동률","하락","공실 증가는 임대료 협상력과 가동률에 부담입니다.","1~4분기"),
 "caprate":("부동산 평가가치","하락","순영업소득이 같을 때 자본환원율 상승은 자산가치를 낮춥니다.","동시~2분기"),
 "device":("기기 가격·수요","혼합","고객의 구매 단가와 부품·장비 주문 여건을 보여줍니다.","1~2분기"),
 "chipdemand":("반도체 수요","상승","출하와 매출 규모를 통해 고객 발주 사이클을 점검합니다.","0~2분기"),
 "chipprice":("메모리 판매단가","상승","같은 규격 출하량에서 시장가격 상승은 메모리 공급사 매출에 유리합니다.","0~2분기"),
 "fab":("팹 투자","상승","반도체 설비투자와 공정장비 발주를 추적합니다.","1~4분기"),
 "solarprice":("태양광 공급망 가격","혼합","경쟁 모듈 판가와 셀·웨이퍼 조달비용 변화에 연결됩니다.","0~2분기"),
 "freight":("해상운임","혼합","선박운영자는 운송수입, 화주는 수송비에 노출됩니다.","0~2분기"),
 "balance":("기말 재고","혼합","수급 완충 규모를 통해 곡물 베이시스와 매입단가가 변합니다.","0~2분기"),
 "pipeline":("개발·승인 환경","혼합","연구 자금 또는 산업의 신약 승인 속도를 가늠합니다.","2~8분기")}


@lru_cache(maxsize=8)
def _industries(path, version):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return {r["ticker"]: r for r in csv.DictReader(stream)}


@lru_cache(maxsize=2)
def _market_names(path,stamp):
    with path.open(encoding="utf-8-sig",newline="") as stream:
        return {r["code"]:r["name_en"] for r in csv.DictReader(stream)}


def exposure_context(data):
    from industry_roles import by_issuer
    path = Path(data) / "nasdaq_industries.csv"
    definitions=Path(data)/"codex_reviewed_taxonomy.csv"
    return (_industries(path, path.stat().st_mtime_ns) if path.is_file() else {}, by_issuer(data),
            _market_names(definitions,definitions.stat().st_mtime_ns) if definitions.is_file() else {})


def exposure_groups(ticker, data, businesses=(), name="", context=None):
    industries, roles, names = context if context is not None else exposure_context(data)
    exchange = industries.get(ticker,{})
    groups = []
    def attach(key, label, source):
        if key and all(g[0] != key for g in groups):
            groups.append((key, label or PROFILES[key]["label"], source))
    def match(words):
        return next((key for key, pattern in RULES if re.search(pattern,words,re.I)), None)
    from industry_roles import HPC
    from operating_markets import rules as operating_rules
    operating={r["code"]:r["profile"] for r in operating_rules()}
    observed=roles.get(exchange.get("cik",""),())
    for r in (*businesses,*observed):
        code=r.get("code","")
        if code.startswith("MAT.MIN."):
            family=code.removeprefix("MAT.MIN.")
            key=next(("mineral_"+k for k in sorted(ORE_SERIES,key=len,reverse=True) if family==k or family.startswith(k+".")),None)
            if key:attach(key,r.get("label") or r.get("detail"),r.get("source"))
        elif code.startswith(HPC+"."):
            key="hpchost" if code.startswith((HPC+".COLO",HPC+".SITE")) else "gpucloud"
            attach(key,r.get("label"),r.get("source"))
        elif code in operating:
            attach(operating[code],r.get("label") or r.get("detail"),r.get("source"))
    if ticker in PILOTS:
        attach(PILOTS[ticker], "", next((r.get("source") for r in businesses if r.get("source")),exchange.get("source")))
    for row in (*businesses,*observed):
        words = " ".join(str(row.get(k) or "") for k in ("label","name","code","path","market_en"))
        code=row.get("code") or ""
        key=match(names[code]) if code in names else None
        key=key or next((val for prefix,val in PREFIXES.items() if code==prefix or code.startswith(prefix+".")),None) or match(words)
        if key and not (ticker in PILOTS and key in {"chip","property","industrial"}):
            attach(key, row.get("label") or row.get("detail"), row.get("source"))
    if not groups:
        key = match(exchange.get("industry","")) or match(name) or SECTORS.get(exchange.get("sector"),"core")
        attach(key, exchange.get("industry_ko"), exchange.get("source"))
    return groups


def store(data):
    db = sqlite3.connect(Path(data)/"indicator_history.sqlite3",timeout=25)
    db.row_factory = sqlite3.Row
    return db


def write_series(data, rows):
    if not rows:
        return
    db = store(data)
    try:
        with db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS obs (
                id TEXT NOT NULL, date TEXT NOT NULL, contract TEXT NOT NULL, value REAL NOT NULL,
                extra TEXT NOT NULL, PRIMARY KEY(id,date,contract)) WITHOUT ROWID""")
            db.executemany("INSERT OR REPLACE INTO obs VALUES (?,?,?,?,?)", rows)
    finally:
        db.close()


def observation(series, when, value, **extra):
    if series not in CATALOG or value is None or value == "" or isinstance(value,bool):
        return None
    try:
        day = date.fromisoformat(when)
        number = float(value)
    except (ValueError, TypeError):
        return None
    if day > date.today() or not math.isfinite(number):
        return None
    return series,when,extra.get("contract",""),number,json.dumps(extra,ensure_ascii=False,allow_nan=False)


def unpack(row):
    return dict(date=row["date"],value=row["value"],**json.loads(row["extra"]))


def read_rows(data, series=None):
    if not (Path(data)/"indicator_history.sqlite3").is_file():
        return []
    db=store(data)
    try:
        if series:
            return [unpack(r) for r in db.execute("SELECT * FROM obs WHERE id=? ORDER BY date,contract",(series,))]
        return [(r["id"],unpack(r)) for r in db.execute("""SELECT o.* FROM
                (SELECT id,max(date) day FROM obs GROUP BY id) d JOIN obs o ON o.id=d.id AND o.date=d.day
                ORDER BY o.id,json_extract(o.extra,'$.expiry'),json_extract(o.extra,'$.delivery'),o.contract""")]
    finally:
        db.close()


@lru_cache(maxsize=8)
def _latest(data, signature):
    result={}
    for key, row in read_rows(data):
        result.setdefault(key,row)
    return result


def latest_values(data):
    path=Path(data)/"indicator_history.sqlite3"
    return _latest(str(data),tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in (path,Path(str(path)+"-wal"))))


def description(key, latest):
    item=CATALOG[key]
    provider=PROVIDERS[item["provider"]]
    value=latest.get(key)
    access=provider["tier"]
    status="관측값 확보" if value else ("계약 데이터 대기" if "기관" in access else "원문 수치 대기")
    return {**item,"category":CHANNELS[item["theme"]][0],"source":provider["url"],"source_name":provider["name"],
            "frequency":{"dram":"거래일","dramcontract":"월","serverdram":"주"}.get(key,provider["frequency"]),
            "kind":("옵션" if item["provider"] in {"cme","cfeopt"} else "선물" if item["provider"] in {"cfe","yahoo"} else "통계·현물"),
            "access":access,"status":status,"latest":value}


DISCLOSED = {
    "dram":r"\bDRAM\b","nand":r"\bNAND\b","hbm":r"\bHBM\b|high.bandwidth memory",
    "indium":r"\bindium\b","gallium":r"\bgallium\b","germanium":r"\bgermanium\b",
    "wafers":r"silicon wafers?","mortgage":r"mortgage rates?","curve":r"yield curve",
    "wti":r"West Texas Intermediate|\bWTI\b","brent":r"Brent crude","gas":r"natural gas prices?",
    "copper":r"\bcopper\b","al":r"\baluminum\b","corn":r"\bcorn\b","soy":r"\bsoybeans?\b",
    "wheat":r"\bwheat\b","rent":r"residential rent","power":r"electricity (?:prices?|costs?)",
    "panamax":r"\bpanamax\b","cape":r"\bcapesize\b","supra":r"\bsupramax\b","bdi":r"Baltic Dry Index",
    "pvsilicon":r"polysilicon prices?","fiber":r"fiber.optic cables?","datavacancy":r"data.center vacancy",
}


def company_links(ticker, data, businesses=(), name="", latest=None, findings=(), context=None):
    values=latest_values(data) if latest is None else latest
    groups=exposure_groups(ticker,data,businesses,name,context)
    ordered={}
    profiles=[PROFILES[key]["series"].split() for key,_,_ in groups]
    for index in range(max(map(len,profiles))):
        for profile, (key,biz,source) in zip(profiles,groups):
            if index>=len(profile):
                continue
            sid=profile[index]
            if sid in ordered or len(ordered)>=50:
                continue
            item=description(sid,values)
            channel,direction,mechanism,lag=CHANNELS[item["theme"]]
            direct=(sid in ORE_SERIES[key[8:]].split() if key.startswith("mineral_") else key!="core" and index<5)
            if key.startswith("mineral_") and direct:
                direction="혼합"
                if "로열티" in biz or "스트리밍" in biz:channel,mechanism="로열티·스트리밍","계약 금속가격과 기준 광산 생산량이 수취액을 결정합니다."
                elif "탐사" in biz or "개발" in biz:channel,mechanism="프로젝트 경제성","광물 가격은 매장량의 경제성과 개발 자금 조달 여건에 영향을 줍니다."
                elif any(s in biz for s in ("제련","가공","분리","자석","재활용")):channel,mechanism="원료·제품 스프레드","원료 가격과 가공 제품 가격의 차이, 가공 수수료를 함께 확인해야 합니다."
                else:channel,direction,mechanism="판매단가","상승","광종·품위와 계약 조건에 따라 기준 금속가격 상승이 광산 판매단가에 반영됩니다."
            if item["theme"]=="chipprice" and key!="memory":
                channel,direction,mechanism="메모리 고객 투자","혼합","메모리 가격은 고객사의 설비투자 및 부품 발주 여건을 보여주는 대리 지표입니다."
            if sid=="copper" and ("케이블" in biz or "케이블" in PROFILES[key]["label"]):
                channel,direction,mechanism="원재료 매입원가","혼합","구리 도체의 매입가격과 고객 계약의 원가 전가 시차가 케이블 마진에 영향을 줍니다."
            if item["theme"]=="freight":
                direction="상승"
                channel,mechanism=("운임 수입","시장 운임이 오르면 운임 재계약 때 매출 단가에 유리합니다.") if key=="shipping" else ("물류비","물류 계약 갱신과 현물 예약 때 운송비가 오를 수 있습니다.")
            ordered[sid]=dict(item,business=biz,business_source=source,channel=channel,direction=direction,
                              mechanism=mechanism,lag=lag,relation="업종 직접 지표" if direct else "대리·거시 지표",
                              basis="업종 노출에 따른 분석 연결 · 시차는 추정 범위")
    rows=list(ordered.values())
    for row in rows:
        pattern=DISCLOSED.get(row["id"])
        if not pattern: continue
        hit=next((f for f in (*businesses,*findings) if re.search(pattern,f.get("quote") or "",re.I)),None)
        if hit:
            row["business_source"]=hit.get("url") or hit.get("source") or row.get("business_source")
            row["evidence"]=hit["quote"]
            row["relation"]="공시에서 관련 항목 언급"
            row["basis"]="공시에서 제품·시장 노출을 확인. 방향과 시차는 분석 가정"
    if findings or businesses:
        rows.sort(key=lambda r:(0 if r.get("evidence") else 1) if r["relation"] in {"공시에서 관련 항목 언급","업종 직접 지표"} else 2)
    return {"indicators":rows,"indicator_coverage":{"linked":len(rows),"observed":sum(bool(x["latest"]) for x in rows)}}


def indicator_detail(data,key):
    if key not in CATALOG:
        return None
    histories=read_rows(data,key)
    item=description(key,latest_values(data))
    last=max((r["date"] for r in histories),default=None)
    contracts=sorted((r for r in histories if r.get("contract") and r["date"]==last),
                     key=lambda r:(r.get("expiry") or r.get("delivery") or "",r["contract"]))
    spread=None
    if item["kind"]=="선물" and len(contracts)>=2:
        near,following=contracts[:2]
        spread=dict(date=last,near=near["contract"],next=following["contract"],near_value=near["value"],
                    next_value=following["value"],value=near["value"]-following["value"],unit=item["unit"])
    return dict(item,observations=histories,contracts=contracts,calendar_spread=spread,count=len(histories))


def shared(companies,data):
    counts=Counter()
    vals=latest_values(data)
    for item in companies:
        links=company_links(item["ticker"],data,name=item.get("name",""),latest=vals)
        counts.update(r["id"] for r in links["indicators"])
    return [dict(description(key,vals),companies=n) for key,n in counts.most_common(50)]
