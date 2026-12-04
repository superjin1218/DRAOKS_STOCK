"""Issuer offerings with a dated source, business stage and comparison scope."""
import csv
import re
from collections import defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit
from filing_window import bounds

FILES=("compute_roles.csv","compute_filing_roles.csv","compute_peer_roles.csv","mineral_roles.csv","semiconductor_roles.csv",
       "healthcare_roles.csv","software_roles.csv","operating_roles.csv","transport_finance_cx_roles.csv","shell_roles.csv","codex_reviewed_roles.csv",
       "filing_verified_roles.csv","reit_roles.csv","watch_filing_roles.csv",*(name+"_external_roles.csv" for name in ("compute","mineral","semiconductor","healthcare","software","operating")))
HPC="TECH.INFRA.HPCLEASE"


def promote_listed_sources(data):
    """Retain previously verified peer disclosures when their issuer joins the local listings."""
    from market_data import _csv, _write_csv
    data=Path(data)
    roster={(r["ticker"],r["cik"]) for r in _csv(data/"universe.csv") if r["cik"]}
    path=data/"filing_verified_roles.csv"
    fields="ticker cik code stage detail date source quote scope".split()
    existing=_csv(path)
    def key(r):
        return tuple(r[f] for f in fields)
    merged={key(r):r for r in existing}
    changed={}
    for filename in FILES:
        if not filename.endswith("_external_roles.csv"):
            continue
        external=data/filename
        source=_csv(external)
        outside=[]
        for row in source:
            if (row["ticker"],row["cik"]) in roster:
                merged[key(row)]=row
            else:
                outside.append(row)
        if len(outside)!=len(source):
            changed[external]=outside
    if not changed:
        return
    # Publish the durable copy first so an interrupted move can be safely retried.
    _write_csv(path,fields,sorted(merged.values(),key=lambda r:(r["ticker"],r["code"],r["date"])))
    for external,rows in changed.items():
        _write_csv(external,fields,rows)


def _read(files):
    return _read_window(files,bounds())


@lru_cache(maxsize=6)
def _read_window(files,window):
    first,last=window
    from filing_research import HOTEL_NON_OPERATING
    grouped=defaultdict(list)
    ended={}
    for path,_ in files:
        with path.open(encoding="utf-8-sig",newline="") as f:
            for row in csv.DictReader(f):
                if path.name=="operating_exits.csv":
                    ended[row["cik"],row["code"]]=row["date"]
                    continue
                if not all(row.get(k) for k in ("ticker","cik","code","stage","detail","source","date","quote","scope")):continue
                if path.name=="watch_filing_roles.csv":
                    from sector_watch import current_role
                    if not current_role(dict(key=row["code"],quote=row["quote"])):continue
                if row["scope"] not in {"company","segment","project"} or urlsplit(row["source"]).scheme!="https":continue
                if not row["cik"].isdigit():continue
                if row["code"]=="CONS.HOSP.HOTEL" and HOTEL_NON_OPERATING.search(row["quote"]):continue
                sec=re.match(r"https://www\.sec\.gov/Archives/edgar/data/(\d+)/",row["source"],re.I)
                if sec and int(sec[1])!=int(row["cik"]):continue
                try:
                    if not first<=date.fromisoformat(row["date"]).isoformat()<=last:continue
                except ValueError:continue
                grouped[row["cik"]].append(row)
    if ended:
        for cik,rows in list(grouped.items()):
            grouped[cik]=[r for r in rows if r["date"]>ended.get((cik,r["code"]),"")]
    return grouped


def role_files(data):
    paths=[Path(data)/name for name in FILES]
    return tuple((p,p.stat().st_mtime_ns) for p in paths if p.is_file())


def by_issuer(data):
    return _read(active_files(data))


def active_files(data):
    path=Path(data)/"operating_exits.csv"
    files=role_files(data)
    return files+((path,path.stat().st_mtime_ns),) if path.is_file() else files


def family(code):
    parts=code.split(".")
    if code.startswith(HPC+"."):return HPC
    if parts[:2]==["MAT","MIN"] and len(parts)>=4:return ".".join(parts[:3])
    if parts[:2]==["SEMI","EQ"] and len(parts)>=5:return ".".join(parts[:4])
    return code


@lru_cache(maxsize=4)
def _index(files,window):
    indexed=defaultdict(set)
    for cik,rows in _read_window(files,window).items():
        for r in rows:indexed[family(r["code"])].add(cik)
    return indexed


def stage_key(r):
    stage=r["stage"]
    if r["code"].startswith("HEALTH.DRUG.") and r["scope"]=="project":
        if not re.search(r"\bphase\s*[1-4]|전임상|허가·승인",stage,re.I):return None
        return re.sub(r"\s+"," ",stage).casefold()
    if stage=="제품 유통":return "distribution"
    if stage in {"시설·장비 임대","부동산 보유·임대"}:return "lease"
    if stage in {"라이선스 제공","반도체 설계 IP 라이선스"}:return "license"
    return relation(r)


def eligible_clinical(code,own,other):
    if not code.startswith("HEALTH.DRUG."):return True
    def modality(k):
        return k.startswith(("HEALTH.DRUG.MOD.","HEALTH.DRUG.RNA.")) or k in {"HEALTH.DRUG.RNA","HEALTH.DRUG.ONC.CART","HEALTH.DRUG.ONC.ADC","HEALTH.DRUG.META.GLP"}
    if modality(code) or len(code.split("."))<4:return False
    a={r["code"] for r in own if modality(r["code"])}
    b={r["code"] for r in other if modality(r["code"])}
    return not (a and b and a.isdisjoint(b))


def control_pairs(data):
    from industry_analysis import csv_rows
    return {(r["parent"],r["subsidiary"]) for r in csv_rows(Path(data)/"industry_control.csv")
            if 0<=(date.today()-date.fromisoformat(r["period"])).days<=460}


def relation(r):
    if r["stage"]=="계약 체결":return "contracted"
    if r["scope"]!="project":return "direct"
    return "contracted" if re.search("계약|건설|착공",r["stage"]) else "project"


def public(r,terms):
    return {**r,"label":terms.get(r["code"],{}).get("name_ko",r["code"]),
            "relation":relation(r),"verification":"issuer_offering","weight":None,"reported_stage":r["stage"]}


def direct_peer_links(data,roster):
    """Group equal issued offerings once for the universe-wide peer coverage count."""
    from industry_analysis import csv_rows
    from itertools import combinations
    files=active_files(data)
    roles=_read(files)
    listed={r["cik"]:r["ticker"] for r in reversed(roster) if r["cik"]}
    symbols=dict(listed)
    external=_read(tuple(f for f in files if f[0].name.endswith("_external_roles.csv") or f[0].name=="operating_exits.csv"))
    for r in csv_rows(Path(data)/"exchange_peer_metrics.csv"):
        cik=r["cik"]
        if cik not in symbols and any(row["ticker"]==r["ticker"] for row in external.get(cik,())):
            symbols[cik]=r["ticker"]
    groups=defaultdict(set)
    for cik in symbols.keys() & roles.keys():
        for role in roles[cik]:
            code=role["code"]
            stage=stage_key(role)
            if stage is not None and code!="FIN.VEH.SEARCH":
                groups[code,stage].add(cik)
    links=defaultdict(set)
    controlled=control_pairs(data)
    for (code,_),issuers in groups.items():
        for a,b in combinations(issuers,2):
            if (a,b) in controlled or (b,a) in controlled or not eligible_clinical(code,roles[a],roles[b]):
                continue
            if a in listed:
                links[a].add(symbols[b])
            if b in listed:
                links[b].add(symbols[a])
    return links


def comparable_rows(data,cik,terms,roster):
    files=active_files(data)
    local=_read(files);own=local.get(str(cik),())
    if not own:return []
    active={r["cik"]:r for r in reversed(roster)}
    from industry_analysis import csv_rows
    controlled=control_pairs(data)
    index=_index(files,bounds())
    candidates=set().union(*(index[family(r["code"])] for r in own))
    all_roles={other:local[other] for other in candidates}
    if candidates-active.keys():
        external=_read(tuple(f for f in files if f[0].name.endswith("_external_roles.csv") or f[0].name=="operating_exits.csv"))
        for r in csv_rows(Path(data)/"exchange_peer_metrics.csv"):
            if r["cik"] in candidates and r["cik"] not in active and any(v["ticker"]==r["ticker"] for v in external.get(r["cik"],())):
                active[r["cik"]]=r
    matches=[]
    for other,roles in all_roles.items():
        if other==str(cik) or other not in active or (str(cik),other) in controlled or (other,str(cik)) in controlled:continue
        options=[]
        for a in own:
            for b in roles:
                if a["code"]=="FIN.VEH.SEARCH":continue
                exact=a["code"]==b["code"]
                if not exact and family(a["code"])!=family(b["code"]):continue
                stage=stage_key(a)
                direct=exact and stage is not None and stage==stage_key(b) and eligible_clinical(a["code"],own,roles)
                if direct and a["code"]=="ENER.UTIL.ELEC.GEN":
                    grid=lambda items:any(x["code"]=="ENER.UTIL.ELEC.TD" for x in items)
                    direct=grid(own)==grid(roles)
                if not direct and a["code"].startswith("HEALTH.DRUG."):continue
                comparable=direct and a["scope"]==b["scope"]=="company"
                options.append(((comparable,direct,exact,relation(a)==relation(b),a["scope"]=="company",b["scope"]=="company"),a,b))
        if not options:continue
        flags,a,b=max(options,key=lambda x:(x[0],x[1]["date"],x[2]["date"]))
        comparable,direct=flags[:2];sym=active[other]
        label=lambda r:terms.get(r["code"],{}).get("name_ko",r["code"])
        limit="양사가 같은 사업을 주력으로 공시했습니다." if comparable else "사업부 비중·개발 단계가 달라 연결 배수는 별도로 봅니다." if direct else "같은 산업의 다른 서비스 또는 사업 단계입니다."
        matches.append((flags,dict(ticker=sym["ticker"],cik=other,name=sym["name"],exchange=sym.get("exchange") or "Nasdaq",code=b["code"],market=label(b),
            relation="same_business_role" if direct else "adjacent_business_role",role="direct" if direct else "auxiliary",
            scope="company" if comparable else "product",include_in_distribution=comparable,
            include_in_screened_distribution=direct and not comparable,similarity_limit=limit,
            evidence=a["quote"],other_quote=b["quote"],url=a["source"],other_url=b["source"],date=b["date"],
            issuer_detail=a["detail"],other_detail=b["detail"],
            issuer_stage=a["stage"],other_stage=b["stage"])))
    matches.sort(key=lambda x:x[1]["ticker"])
    matches.sort(key=lambda x:x[0],reverse=True)
    rows=[r for _,r in matches]
    seen={r["cik"] for r in rows}
    for r in rows:
        if any(parent==r["cik"] and child in seen for parent,child in controlled):
            r.update(include_in_distribution=False,include_in_screened_distribution=False,
                     similarity_limit=r["similarity_limit"]+" 연결 자회사가 비교 목록에 별도로 있어 모회사 수치는 분포에서 제외합니다.")
    return rows


def _compact_term(value):
    return re.sub(r"[\s·()/–-]+","",value.casefold())


@lru_cache(maxsize=16384)
def _search_terms(ko,en,code,examples):
    names=(ko,en,code)
    name_words=frozenset(re.findall(r"[a-z0-9가-힣]+"," ".join(names).casefold()))
    example_words=frozenset(re.findall(r"[a-z0-9가-힣]+",examples.casefold()))
    return tuple(map(_compact_term,names)),name_words,example_words,_compact_term(examples)


def search(query,industries,limit=6):
    q=" ".join(query.casefold().split())
    if not q:return []
    needle=_compact_term(q)
    if not needle:return []
    found=[]
    for r in industries:
        names,name_words,example_words,example=_search_terms(r["name_ko"],r["name_en"],r["code"],r.get("examples",""))
        if needle in names:score=0
        elif needle in name_words:score=1
        elif needle in example_words:score=3
        elif len(needle)>1 and any(needle in x for x in names):score=2
        elif len(needle)>1 and needle in example:score=4
        else:continue
        found.append((score+(2 if r.get("level")=="broad" else 0),not r.get("member_count"),r["code"].count("."),r["code"],r))
    found.sort(key=lambda item:item[:4])
    return [dict(code=r["code"],name=r["name_ko"],path=r["path"],member_count=r["member_count"],
                 verified_count=r.get("verified_count",0)) for *_,r in found[:limit]]
