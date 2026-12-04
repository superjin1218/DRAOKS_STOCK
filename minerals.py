"""Mining, processing and royalties are distinct commodity exposures."""
import csv
import gzip
import hashlib
import json
import re
from pathlib import Path

from filing_research import open_store

# Code, Korean label, English label, unambiguous commercial mineral names.
METALS={
 "GOLD":("금","Gold",r"gold"),"SILVER":("은","Silver",r"silver"),
 "COPPER":("구리","Copper",r"copper"),"AL":("알루미늄","Aluminum",r"alumin[ui]um|aluminum|alumina|bauxite"),
 "RARE":("희토류","Rare earths",r"rare earth(?:s| elements?| oxides?)?|rare[- ]earths?"),
 "RARE.LIGHT":("경희토류","Light rare earths",r"light rare[- ]earths?|neodymium|praseodymium|NdPr|lanthanum|cerium"),
 "RARE.HEAVY":("중희토류","Heavy rare earths",r"heavy rare[- ]earths?|dysprosium|terbium|yttrium"),
 "URANIUM":("우라늄","Uranium",r"uranium|U3O8"),
 "LI":("리튬","Lithium",r"lithium|spodumene"),"NICKEL":("니켈","Nickel",r"nickel"),
 "ZINC":("아연","Zinc",r"zinc"),"PGM":("백금족","Platinum group metals",r"platinum(?:[- ]group metals?)?|palladium|rhodium"),
 "IRON":("철광석","Iron ore",r"iron ore|iron pellets?|iron concentrate"),
 "COBALT":("코발트","Cobalt",r"cobalt"),"MANG":("망간","Manganese",r"manganese"),
 "TITANIUM":("티타늄","Titanium",r"titanium|rutile|ilmenite"),"VANADIUM":("바나듐","Vanadium",r"vanadium"),
 "GRAPHITE":("흑연","Graphite",r"graphite"),"ANTIMONY":("안티모니","Antimony",r"antimony|stibnite"),
 "NIOBIUM":("니오븀","Niobium",r"niobium|ferroniobium"),"TIN":("주석","Tin",r"tin"),
 "SCANDIUM":("스칸듐","Scandium",r"scandium"),"LEAD":("납","Lead metal",r"lead concentrates?|lead[- ]zinc|zinc[- ]lead|(?:copper|silver|zinc),? and lead|lead and zinc"),
 "TUNGSTEN":("텅스텐","Tungsten",r"tungsten|wolfram"),"POTASH":("칼륨 비료 광물","Potash",r"potash"),
 "PHOS":("인광석","Phosphate rock",r"phosphate rock|phosphate deposits?"),
 "STEEL":("철강·철스크랩","Steel and ferrous scrap",r"steel|ferrous scrap"),
 "SI":("금속 규소·규소 합금","Silicon metal and silicon alloys",r"silicon metal|silicon-based alloys"),
 "SAND":("규사","Silica sand",r"silica sand|frac sand"),
 "LIME":("석회석·석회","Limestone and lime",r"limestone|quicklime"),
 "BORON":("붕산염","Borates",r"borates?|boric acid"),
 "MOLY":("몰리브덴","Molybdenum",r"molybdenum|molybdenite"),
 "ZR":("지르콘·지르코늄","Zircon and zirconium",r"zircon|zirconium"),
 "BR":("브롬","Bromine",r"bromine"),
 "SALT":("천일·암염","Salt",r"crude salt|rock salt|salt ponds?"),
}
STAGES={
 "EXP":("탐사","Mineral exploration","지질 조사·탐사 시추·표적 광상 탐색","판매량·가능 매장량만 언급"),
 "DEV":("광산 개발·건설","Mine development and construction","발행사가 개발 중인 광산의 허가·타당성 조사·건설","향후 생산을 현재 생산으로 분류"),
 "MINE":("광산 생산","Mine production","가동 중인 광산에서 채굴·생산한 금속","광석 구매 또는 전방 고객 산업"),
 "CONC":("선광·정광","Beneficiation and concentration","채굴 원료를 선별·농축해 정광을 생산","정광 구매·판매가격만 기재"),
 "REF":("제련·정련","Smelting and refining","직접 제련·정련해 정제 금속·화합물을 생산","외부 정련소로 보내는 채굴업체"),
 "REC":("재활용·금속 회수","Recycling and recovery","폐기물·스크랩·폐배터리에서 해당 금속 회수","재활용 가능성 또는 원료 구매"),
 "FAB":("압연·압출·가공","Downstream fabrication","금속을 직접 압연·압출·합금·가공","가공 제품을 구입하는 수요기업"),
 "ROY":("로열티·스트리밍","Royalty and streaming","광산에 대한 로열티·금속 스트림 권리 보유","광산 운영사 또는 로열티 지급자"),
 "BY":("부산물 생산","By-product production","다른 주력 금속을 채굴하면서 회수한 부산물","주력 금속 또는 가격 추종 ETF"),
 "SEP":("희토류 화학 분리","Rare-earth separation","혼합 원료를 개별 또는 혼합 NdPr 등 산화물로 분리","분리하지 않은 원광·혼합 정광"),
 "MAG":("영구자석 제조","Permanent magnet manufacturing","NdFeB 등 희토류 영구자석 제조","자석을 사용하는 모터·기기 업체"),
 "PILOTSEP":("시험 분리·고객 인증","Pilot separation and qualification","소규모로 분리한 산화물 시료와 고객 인증","상업 규모 제품의 판매"),
 "PILOTREC":("재활용 기술 실증","Pilot-scale recycling","폐배터리 등에서 회수 공정 시험 또는 실증","상업 규모 가동"),
 "PILOTREF":("정련 시제품·고객 인증","Pilot refining and qualification","정련 제품 시료를 생산해 고객 인증 수행","상업 정련 생산"),
 "BUILD":("가공 공장 개발·건설","Processing facility development","금속화·가공 공장 착공 또는 건설 공시","광산 개발 또는 가동 중인 설비"),
 "COMP":("자석 부품 판매","Magnet components and sales","희토류 자석·부품을 외부 고객에게 판매","자체 영구자석 생산 여부 미확인"),
 "BAUX":("보크사이트 광산","Bauxite mining","알루미늄 원료인 보크사이트의 채굴","알루미나 정제·알루미늄 압출"),
 "ALUMINA":("알루미나 정제","Alumina refining","보크사이트를 알루미나로 정제","알루미나 구매 또는 알루미늄 전해 제련"),
}
REGEX={k:re.compile(r"(?<![A-Za-z])(?:"+v[2]+r")(?![A-Za-z])",re.I) for k,v in METALS.items()}
COMMODITY=re.compile("|".join("(?:"+r.pattern+")" for r in REGEX.values()),re.I)


def stages(metal):
    if metal=="STEEL":return ["REF","REC","FAB"]
    if metal=="SI":return ["REF","FAB"]
    if metal in {"BR","SALT"}:return ["EXP","MINE","REF","BY"]
    if metal in {"LIME","SAND","BORON"}:
        return ["EXP","DEV","MINE","CONC","REF","PILOTREF","FAB"]
    common=["EXP","DEV","MINE","CONC","REF","REC","ROY","BY"]
    if metal in {"AL","COPPER","NICKEL","ZINC","PGM","TITANIUM","TUNGSTEN","MOLY","ZR"}:common.append("FAB")
    if metal=="AL":common+=["BAUX","ALUMINA"]
    if metal in {"LI","NICKEL","COBALT","LEAD"}:common.extend(["PILOTREC","BUILD"])
    if metal.startswith("RARE"):common+=["SEP","PILOTSEP","MAG","FAB","BUILD","COMP"]
    return common


PROCESS={
 ("LIME","FAB"):("분쇄·소성·석회 제품 제조","Limestone crushing and lime calcination",
                 "석회석을 분쇄·분급하거나 가마에서 소성해 생석회 등 석회 제품 생산","석회 구매나 석회석 채굴만 수행"),
 ("LIME","REF"):("석회 정제·정제 제품 생산","Lime purification","불순물 제거 등 석회 성분 정제","채석·분쇄 또는 외부 석회 구매"),
 ("SAND","FAB"):("세척·건조·입도 가공","Sand washing, drying and sizing","규사의 세척·건조·입도 조정","모래를 구매해 사용하는 기업"),
 ("SAND","REF"):("고순도 규사 정제","Silica sand purification","불순물을 제거해 고순도 규사 생산","채취·운송만 수행"),
 ("BORON","FAB"):("붕산염 소재 가공","Borate products manufacturing","붕산염을 원료로 붕소계 소재 가공","붕산염 구매만 수행"),
 ("BORON","REF"):("붕산·붕산염 정제","Borate and boric acid refining","붕산·붕산염 정제 제품 생산","광상 평가·염수 채취"),
 ("BORON","PILOTREF"):("붕산 시료 생산·고객 인증","Boric acid pilot production and qualification","시험 설비에서 붕산 시료를 생산해 고객 인증을 수행","상업 공장 가동"),
 ("BR","REF"):("염수 추출·브롬 정제","Brine extraction and bromine refining","염수에서 브롬을 추출·정제","브롬화 화학제품 구매"),
 ("SALT","REF"):("세정·정제염 생산","Salt washing and refining","원염을 세정·정제해 판매용 소금 생산","소금 유통 또는 염수 구매"),
 ("RARE","FAB"):("금속화·합금 제조","Rare-earth metallization and alloying","희토류 금속·합금 생산","자석용 금속 구매"),
 ("SI","REF"):("금속 규소 제련","Silicon metal smelting","금속 규소 및 규소계 합금 생산","웨이퍼 가공과 반도체 설계"),
 ("SI","FAB"):("규소 합금 가공","Silicon alloy processing","규소계 합금을 가공해 제품 생산","반도체 설계"),
 ("STEEL","FAB"):("압연·강관·구조재 가공","Steel rolling and fabrication","강판·강관·건축 구조재 가공","철광석 생산 및 단순 유통"),
 ("TITANIUM","FAB"):("금속 분말·티타늄 소재 가공","Titanium powder and metal fabrication","티타늄 분말·합금·가공 제품 제조","티타늄 가공품 구매"),
 ("TUNGSTEN","FAB"):("분말·소결 소재 가공","Tungsten powder and sintered products","텅스텐 분말·소결 또는 후가공 제품 제조","광산 및 정광 판매"),
 ("MOLY","FAB"):("분말·소결 소재 가공","Molybdenum powder and sintered products","몰리브덴 분말·소결 또는 후가공 제품 제조","광산 및 정광 판매"),
}


def stage_spec(metal,key):
    family="RARE" if metal.startswith("RARE.") else metal
    return PROCESS.get((family,key),STAGES[key])


def taxonomy():
    terms=[]
    for k,(ko,en,_) in METALS.items():
        code="MAT.MIN."+k
        terms.append(dict(code=code,parent=code.rsplit(".",1)[0],name_ko=ko+" 광물·금속",name_en=en+" value chain",
            definition=ko+"의 탐사·생산·가공·권리 등 단계별 직접 사업 노출",inclusion="해당 광종과 발행사의 사업 역할을 공시로 특정",
            exclusion="금속 단순 구매, 고객사의 광산, 가치 환산량만 기재",examples="해당 광종의 광산 또는 가공 사업",
            basis="SEC 정기공시·첨부 연차정보 및 발행사 원문"))
        for key in stages(k):
            stage,eng,include,exclude=stage_spec(k,key)
            terms.append(dict(code=code+"."+key,parent=code,name_ko=ko+" "+stage,name_en=en+" – "+eng,
                definition=ko+" 가치사슬에서 "+stage+"에 해당하는 사업",inclusion=include,exclusion=exclude,
                examples=ko+" "+stage,basis="SEC 정기공시·첨부 연차정보 및 발행사 원문"))
    return terms


def candidates(data):
    with (data/"nasdaq_industries.csv").open(encoding="utf-8-sig",newline="") as f:
        nasdaq={r["cik"] for r in csv.DictReader(f) if r["industry"] in {"Metal Mining","Other Metals and Minerals","Precious Metals",
               "Aluminum","Metal Fabrications","Steel/Iron Ore","Mining & Quarrying of Nonmetallic Minerals (No Fuels)","Coal Mining"}}
    with open_store(data) as db:
        names={}
        for r in db.execute("SELECT cik,ticker,sic,name FROM issuers"):
            if (r["cik"] in nasdaq or r["sic"].startswith(("10","12","14","33")) or
                  re.search(r"\b(?:mining|metals|resources|uranium|lithium|gold|silver|copper|graphite|rare earth|alloys|minerals)\b",r["name"],re.I)):
                names[r["cik"]]=r["ticker"]
        for r in db.execute("""SELECT DISTINCT e.cik,i.ticker,e.quote FROM evidence e JOIN issuers i USING(cik)
             WHERE e.category='business_description' AND (lower(e.quote) LIKE '%mining%' OR lower(e.quote) LIKE '%smelter%'
             OR lower(e.quote) LIKE '%rare earth%' OR lower(e.quote) LIKE '%exploration%')"""):
            if COMMODITY.search(r["quote"]):
                names[r["cik"]]=r["ticker"]
    return names


OWN=re.compile(r"\b(?:we|our|the company|the corporation|the issuer|the group's)\b",re.I)
SKIP=re.compile(r"historic(?:ally)?|previously (?:owned|operated)|ceased|shut down|suspended|care and maintenance|reserve price|spot price|pricing assumption|compared to|sensitivity analysis|metallurgical test work|equivalent ounces|gold equivalent|silver equivalent|commodity prices|uncertain|price volatility|if we|we may|third.part(?:y|ies)|our customers|our suppliers|offtake agreement|purchase agreement|sourced from|forward.looking|ounces? of gold equivalent|risk factor|fair value|negotiations|acqui(?:sition|red) of|unrelated party|prior owner|sold the mine|royalt(?:y|ies) (?:payable|paid)|mining industr(?:y|ies)|world.s largest producer|market demand|in the world|in the industry|investment portfolio|price of",re.I)
FUTURE=re.compile(r"\b(?:potential|proposed|intends?|expects?|plans?|subject to|feasibility|preliminary economic|aims?|we will|would|future|being built|goal|will be|to begin|not yet|not commenced|under development|projected production)\b",re.I)
ACTION={
 "EXP":r"exploration[- ]stage (?:mining |mineral )?(?:company|issuer)|(?:exploration|exploring) (?:for |of )?[^.;]{0,45}(?:deposits?|projects?|properties)|(?:our|the company's) (?:principal |primary )?(?:business|focus) (?:is|includes)[^.;]{0,45}explor|(?:we|the company) (?:are |is |primarily )?(?:explor(?:e|ing)|engaged in (?:the )?exploration)|(?:we|our company) (?:completed|commenced|initiated|conducted) (?:a |an |the )?[^.;]{0,25}drill(?:ing)? program",
 "DEV":r"advanced.stage (?:development|project)|(?:we|the company) (?:are|is) (?:currently )?(?:developing|advancing|constructing)[^.;]{0,100}(?:mine|project|deposit)|(?:our|the company's) [^.;]{0,75}(?:feasibility study|mine development|mine construction)|(?:we|the company) (?:are|is) (?:aiming|planning) to commence [^.;]{0,35}production at",
 "MINE":r"(?:we|the company) (?:are|is) (?:a|an) [^.;]{0,60}(?:producer|production company|mining company with operating mines)|(?:we|the company) (?:currently |also |have )?(?:operat(?:e|es|ing)|own and operate) [^.;]{0,80}(?:mine|open pit|mining complex)|(?:we|the company) (?:have |also )?(?:produced|extracted|mined) (?:approximately |a total of |over |nearly )?[\d,]+(?:\.\d+)?\s*(?:million |thousand )?(?:ounces|oz|pounds|tonnes|tons|kilograms)\b|(?:our|the company's) (?:gold|silver|copper|zinc|uranium|lithium|nickel) (?:production|output) (?:totaled|totalled|amounted|was)",
 "CONC":r"(?:we|the company) (?:currently |also )?(?:produce|produces|produced|sell|sells) [^.;]{0,60}concentrates?\b|(?:our|the company's) [^.;]{0,30}(?:concentrator|concentrate production) (?:operated|processed|produced)",
 "REF":r"(?:we|the company) (?:currently |also )?(?:own and operate|operate|operates) [^.;]{0,75}(?:smelter|refiner(?:y|ies))|(?:we|the company) (?:produce|produced|manufacture) [^.;]{0,65}(?:primary aluminum|refined (?:copper|silver|gold|nickel|zinc))",
 "REC":r"(?:we|the company) (?:currently |also )?(?:recover|recycle|recycles|recovered|recycled) [^.;]{0,90}(?:scrap|batteries|waste|spent|tailings)|(?:we|the company) (?:are|is) (?:a|an) [^.;]{0,70}(?:metals? recycler|recycling company)|(?:our|the company's) (?:battery |metal |lithium.ion )?recycling (?:operations|facility) (?:processed|recovered|produced)",
 "FAB":r"(?:we|the company) (?:are|is) (?:one of the few|a|an) [^.;]{0,90}(?:semi.fabricated producers?|fabricator|extrud|rolling mill)|(?:we|the company) (?:manufacture|produce|sell|provide) [^.;]{0,65}(?:flat.rolled|extruded|extrusions|rolled products|rolled sheet)",
 "ROY":r"(?:we|the company) (?:own|owns|hold|holds|purchase and manage) [^.;]{0,90}(?:royalt(?:y|ies)|stream(?:s|ing)?)\b|(?:we|the company) (?:are|is) (?:a|an) [^.;]{0,85}(?:royalty|streaming) (?:and streaming |and royalty )?(?:company|business)|our (?:principal |primary )?business (?:is|consists) [^.;]{0,85}(?:stream|royalt)",
 "BY":r"\b(?:as (?:a |an )?by[- ]products?|by[- ]product [^.;]{0,30}(?:production|sales)|by[- ]products? (?:include|consist))",
 "SEP":r"(?:we|the company) (?:operate|owns and operates|produce|separate) [^.;]{0,70}(?:rare.earth separation|separated [^.;]{0,20}oxides?)",
 "MAG":r"(?:we|the company) (?:produce|manufacture|produced|manufactured|commenced (?:commercial )?production of) [^.;]{0,85}(?:permanent magnets?|NdFeB magnets?)",
 "BAUX":r"(?:we|the company) (?:own and operate|operate|mines?|produce|produced) [^.;]{0,55}bauxite",
 "ALUMINA":r"(?:we|the company) (?:own and operate|operate|refine|produce|produced) [^.;]{0,55}alumina",
}
ACTION={k:re.compile(v,re.I) for k,v in ACTION.items()}

def exited_exploration(text):
    """A dated move away from exploration supersedes older portfolio descriptions."""
    match=re.search(r"\b(?:we|the company)\b[^.;]{0,95}(?:focus away from|discontinued|ceased)\s+([^.;]{1,55}?)\s+exploration\b",text,re.I)
    return {metal for metal,pattern in REGEX.items() if pattern.search(match[1])} if match else set()


def evidence(text,metal,stage):
    if len(text)>610 or len(text)<30 or not OWN.search(text) or SKIP.search(text):
        return False
    signals=list(REGEX[metal].finditer(text))
    action=ACTION[stage].search(text)
    if not signals or not action or (stage not in {"EXP","DEV"} and FUTURE.search(text)):
        return False
    if stage=="EXP" and (metal in exited_exploration(text) or "may become interested in" in text.lower()):
        return False
    if re.search(r"not currently have|not an attractive|does not have the scale|letter of intent to acquire|option to acquire|we did not|ceased operations|it is possible that|may impact decisions|our failure to|failure to (?:obtain|complete)|may be found|if they were to be produced|expectations regarding|subject to (?:numerous|economic) risks|prices for|market prices|purchasers of",text,re.I):
        return False
    if stage=="DEV" and re.search(r"(?:developing|advancing) (?:a potential drill program|multiple near-mine and regional targets)",text,re.I):
        return False
    if stage!="ROY" and re.search(r"royalt(?:y|ies)|streaming rights|metal stream",text,re.I):
        return False
    if stage in {"SEP","MAG"} and not metal.startswith("RARE"):
        return False
    # A price expressed in metal-equivalent units and someone else's mine do
    # not establish a company's own commercial activity.
    near=[m for m in signals if min(abs(m.start()-action.end()),abs(action.start()-m.end()))<=90
          or action.start()<=m.start()<=action.end()]
    near=[m for m in near if not re.match(r"\s+(?:Corp\b|Corporation|Inc\b|Ltd\b|Limited|equivalent|prices?\b|costs?\b)",text[m.end():],re.I)]
    if not near:
        return False
    if stage=="MINE" and (metal=="AL" and re.search(r"primary alumin",text,re.I) or "concentrate" in text.lower()
                           or re.search(r"\b(?:smelt|refin|recycl|alloy|fabricat)",text,re.I)):
        return False
    if stage=="BY" and not re.search(r"(?:we|our|the company).{0,80}(?:produc|mining|mined|recover|sell)",text,re.I):
        return False
    if stage=="BY":
        components=re.findall(r"(?:produc(?:e|es|ed|ing)|recovers?|with)\s+([^.;]{1,80}?)\s+as (?:a |an )?by[- ]products?|by[- ]products? (?:include|comprise)\s+([^.;]{1,70})",text,re.I)
        if not any(REGEX[metal].search(a or b) for a,b in components):
            return False
    if stage=="CONC":
        prefix=re.split(r"\bconcentrates?\b",text,flags=re.I)[0]
        subject=re.split(r"\bas well as\b|\bdor[ée]\b|\bwhereas\b",prefix,flags=re.I)[-1]
        if not REGEX[metal].search(subject):
            return False
    # Commodity-by-product lists are intentionally handled only under BY.
    if stage!="BY" and re.search(r"by[- ]product",text,re.I):
        return False
    if stage=="ROY" and re.search(r"\b(?:must pay|grant|payable|subject to a|burdened by)\b",text,re.I):
        return False
    return True


def source_blocks(data,cik):
    cache=data.parent/".cache"/"filing-research"/"texts"
    with open_store(data) as db:
        primary=[dict(r) for r in db.execute("""SELECT accession,url,filed,form FROM filings WHERE cik=? AND active=1
            AND status='reviewed' AND priority<=2 ORDER BY filed DESC""",(cik,))]
        annex=[dict(r) for r in db.execute("""SELECT f.accession,x.url,f.filed,f.form FROM reviewed_exhibits x JOIN filings f USING(accession)
            WHERE f.cik=? AND f.active=1 AND x.status='reviewed' ORDER BY f.filed DESC""",(cik,))]
    for row,extra in [(r,False) for r in primary]+[(r,True) for r in annex]:
        suffix=".exhibit."+hashlib.sha256(row["url"].encode()).hexdigest()[:14] if extra else ""
        doc=cache/(row["accession"]+suffix+".json.gz")
        if doc.is_file():
            yield row,json.loads(gzip.decompress(doc.read_bytes()))


def sentences(blocks):
    for block in blocks:
        if not 30<=len(block)<=7500 or not COMMODITY.search(block):
            continue
        for s in re.split(r"(?<!U\.S\.)(?<!Inc\.)(?<!Ltd\.)(?<=[.!?])\s+(?=[A-Z])|[;•]",block):
            text=" ".join(s.split())
            if 30<=len(text)<=610 and COMMODITY.search(text):
                yield text
