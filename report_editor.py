"""Compose a single evidence-linked reader specification for HTML and print."""
import math
from datetime import datetime
from urllib.parse import urlsplit

from fslr_case import CUTOFF, case_comparison, case_pages, case_tables, publication_inputs
from report_methods import PROFILES, ROLES, SKILLS


CASES = ("bear", "base", "bull")
LABEL = {"bear":"보수", "base":"기준", "bull":"낙관", "pass":"통과", "fail":"불일치",
         "unavailable":"자료 부족", "skipped":"생략", "completed":"완료", "verified":"확인", "withheld":"보류",
         "conditional":"조건부 계산", "success":"완료", "ok":"완료", "done":"완료", "partial":"일부 확인"}
METRICS = {
    "orders_value":"신규 수주액", "delivered_revenue":"인도 매출", "units_shipped":"출하량", "realized_asp":"실현단가",
    "backlog_value":"계약잔고 금액", "backlog_gw":"계약잔고 용량", "opening_arr":"기초 ARR", "net_retention":"순유지율",
    "new_arr":"신규 ARR", "transactions":"거래 건수", "avg_ticket":"객단가", "volume_boe":"판매 석유환산배럴",
    "realized_boe":"배럴당 실현가", "available_cash":"가용현금", "quarterly_cash_burn":"분기 현금 소진액",
    "net_earned_premiums":"순경과보험료", "combined_ratio":"합산비율", "annual_noi":"연간 순영업소득",
    "cap_rate":"자본환원율", "rate_base":"요금산정 자산", "equity_ratio":"자기자본비중", "allowed_roe":"허용 ROE",
    "gmv":"거래액", "take_rate":"수수료율", "valuation_multiple":"평가 배수", "ebit":"영업이익", "ebitdax":"탐사비 차감 전 EBITDA",
    "diluted_eps":"희석 EPS", "interest_bearing_debt":"이자부 부채", "other_senior_claims":"기타 선순위 청구권",
    "participating_common_shares":"가치 배분 대상 주식수", "ending_arr":"기말 ARR", "risk_adjusted_asset_pv":"위험조정 자산 현재가치",
    "avg_earning_assets":"평균 이자수익자산","nim":"순이자마진","tbv_per_common_share":"보통주 주당유형자산가치",
    "bv_per_common_share":"보통주 주당장부가", "property_value":"부동산 가치", "opening_available_cash":"기초 가용현금",
    "minimum_cash":"최소 운영현금", "forecast_cfo_after_interest":"이자 반영 후 영업현금 전망", "planned_capex":"설비투자 계획",
    "principal_due":"상환 예정원금", "available_committed_financing":"실제 인출 가능한 확약 자금",
    "repricable_volume_gw":"재가격 가능 판매량(GW)", "recognized_arr_fraction":"해당 분기 매출에 반영되는 ARR 비중",
    "unhedged_volume_boe":"미헤지 에너지 판매량", "unrisked_asset_pv":"성공확률 조정 전 자산 현재가치", "success_probability":"성공확률",
}

# Questions define research scope. They are never represented as facts about the issuer.
SECTOR_QUESTIONS = {
    "orders":("확정 발주·취소권·예산 승인","인도 검수와 진행률 중 어떤 조건에서 계약자산이 매출채권으로 바뀌는가?"),
    "hardware":("고객 설비투자·도입 대수·재고 일수","설치·성능 검수와 고객 인도 가운데 언제 장비 매출을 인식하는가? 서비스 매출의 수금 일정은 다른가?"),
    "solar":("전력 프로젝트 착공·계통연결·물량 취소","적격 모듈 인도, 고객의 대금 지급, 제조공제의 현금 회수는 각각 언제 일어나는가?"),
    "saas":("기존 고객 순유지율·신규 계약 규모","구독 계약의 선수 청구, 서비스 제공, ARR와 GAAP 매출의 기간이 어떻게 다른가?"),
    "consumer":("점포 방문·거래 건수·객단가","할인·반품·회원권 이연을 거친 뒤 고객 거래액 중 얼마를 이번 분기 매출로 인식하는가?"),
    "commodities":("생산량·지역별 가격차·헤지 물량","판매한 물량의 실현가격에 운송비와 헤지가 어떤 시차로 반영되는가?"),
    "biotech":("임상 결과·승인 일정·급여 적용","허가나 단계별 기술료의 조건이 언제 충족되며 승인 지연 시 어느 분기에 현금의 추가 조달이 필요한가?"),
    "banks":("대출수요·대출 재가격·예금 조달비용","이자수익자산과 순이자마진의 변화가 순이자수익과 충당금 후 이익에 어떻게 반영되는가?"),
    "insurance":("보험료 갱신률·인상률·손해 발생 추이","수입보험료가 경과보험료로 인식되는 속도와 보험금 지급·준비금 재산정 시점이 어떻게 다른가?"),
    "reit":("점유율·갱신 임대료·임차인 이탈","임대계약 만기, 무상임대기간 및 임차인 지원이 실제 수취 임대료와 NOI에 언제 반영되는가?"),
    "utility":("규제요금 승인·요금기반 자산·부하 성장","새 설비투자를 요금기반 자산에 반영하는 시점과 허용 수익률이 현금 회수보다 얼마나 늦는가?"),
    "platform":("이용자·거래액·광고 단가","거래총액 중 수수료로 남는 몫과 광고 매출 인식 시점은 어떻게 다른가?"),
}


def _number(x, digits=1, scale=1):
    if not isinstance(x, (float,int)) or isinstance(x,bool) or not math.isfinite(x):
        return "미확인"
    return f"{x/scale:,.{digits}f}"


def _pct(x):
    return _number(x*100,1)+"%" if isinstance(x,(float,int)) and math.isfinite(x) else "미확인"


def _consensus_revenue_comparison(row, as_of):
    check = row.get("metric_comparisons", {}).get("revenue") or {}
    observations = check.get("observations") or []
    if not observations or any(not o.get("asof") or str(o["asof"])[:10] > as_of for o in observations):
        return [], []
    withheld = check.get("selection") == "withheld"
    reason = check.get("reason") or {
        "different_period":"제공처별 결산 기간이 다름", "different_currency":"원표시 통화가 다름",
        "divergent":"동일 통화의 예상 매출 차이", "unit_unverified":"원통화 또는 단위 확인 중",
    }.get(check.get("status"), "예상 매출 원문 대조")
    if check.get("status") == "divergent" and isinstance(check.get("difference_pct"), (float,int)):
        reason += f" · 최저값 대비 차이 {check['difference_pct']:,.1f}%"
    values, sources = [], []
    for o in observations:
        selected = "보류" if withheld else ("표시값" if o.get("selected") else "대조값")
        currency = o.get("currency") or "통화 미확인"
        value = o.get("value")
        amount = (f"{value:,.3f}".rstrip("0").rstrip(".")
                  if isinstance(value, (int, float)) and math.isfinite(value) else "미확인")
        provider = o.get("provider") or "제공처 미확인"
        period = row.get("period_label") or str(row["year"])
        if o.get("period_end"):
            end = o["period_end"][:7] if o.get("period_precision") == "month" else o["period_end"]
            period += f" · {end} 결산"
        asof = ("조회일 " if o.get("asof_kind") == "조회일" else "") + o["asof"]
        values.append([period, provider, f"{amount} {currency}", asof, selected, reason])
        for key, label in (("source", provider), ("evidence_source", "대조 근거")):
            if o.get(key):
                sources.append(dict(url=o[key], title=label, published=o["asof"]))
    return values, sources


def _public(src, evidence):
    try:
        url = urlsplit(src.get("url",""))
        d = str(src["published"])
        cutoff = evidence["as_of"]
        if url.scheme not in ("https","http") or not url.hostname or url.username or d[:10] > cutoff:
            return False
        datetime.fromisoformat(d)
        if d[:10] != cutoff:
            return True
        # A dated closing print is point-in-time evidence. Other same-day releases need their time.
        when = src.get("accepted_at") or src.get("accepted") or src.get("published_at") or d
        dt = datetime.fromisoformat(when)
        if dt.utcoffset() is not None:
            return dt <= datetime.fromisoformat(evidence["cutoff"])
        return (src.get("id")=="stock" and src.get("url","").startswith("https://investor.firstsolar.com/stock-info/")
                and cutoff==CUTOFF) or src.get("kind")=="regular_close"
    except (KeyError,TypeError,ValueError):
        return False


def _catalog(evidence):
    catalog = {}
    for f in evidence.get("filings",[]):
        s = dict(url=f.get("url"),title=f.get("form","공시")+" · "+str(f.get("report","")),
                 published=f.get("date"),accepted_at=f.get("accepted_at"),locator=f.get("accession",""))
        if _public(s,evidence):
            catalog[s["url"]] = s
    for s in evidence.get("sources",[]):
        if _public(s,evidence):
            src = {**s,"title":s.get("title") or s.get("form") or "공시 원문",
                   "locator":s.get("locator") or s.get("section") or ""}
            for key in (src.get("id"),src["url"]):
                if key:
                    catalog[key] = src
    for f in evidence.get("facts",[]):
        if not isinstance(f,dict) or f.get("source") in catalog:
            continue
        s = {"url":f.get("source"),"published":f.get("filed"),"accepted_at":f.get("accepted_at") or f.get("accepted"),
             "title":"SEC 공시 재무 원표","locator":"재무제표 및 원문 XBRL"}
        if _public(s,evidence):
            catalog[s["url"]] = s
    multiple=evidence.get("valuation_as_of") or {}
    if multiple.get("price_date")==evidence.get("as_of") and multiple.get("price_source"):
        close=dict(kind="regular_close",url=multiple["price_source"],title="기준 거래일 종가",
                   published=multiple["price_date"],locator=multiple["price_date"])
        if _public(close,evidence):catalog.setdefault(close["url"],close)
    return catalog


def _sources(catalog, keys):
    found = {}
    for k in keys:
        s = catalog.get(k)
        if s:
            found[(s["url"],s.get("locator"))] = {p:s[p] for p in ("title","url","locator","published","quote") if s.get(p)}
    return list(found.values())


def _reviewed(investigations, catalog):
    verified = []
    seen = set()
    for role, result in investigations.items():
        if role not in ROLES or not isinstance(result,dict):
            continue
        for f in result.get("findings",[]):
            if not isinstance(f,dict) or f.get("verified") is not True:
                continue
            src = catalog.get(f.get("source_id"))
            claim, quote = f.get("claim"), f.get("quote")
            if not src or not isinstance(claim,str) or not isinstance(quote,str) or not quote.strip() or not claim.strip():
                continue
            flat = lambda value:" ".join(str(value or "").split()).casefold()
            if flat(quote) not in flat(str(src.get("text",""))+" "+str(src.get("quote",""))):
                continue
            if (claim,src["url"]) not in seen:
                verified.append(dict(role=role, claim=claim, quote=quote, source_id=f["source_id"]))
                seen.add((claim,src["url"]))
    return verified


def _page(title, headline, body=(), columns=(), rows=(), sources=()):
    return dict(title=title,headline=headline,body=list(body),columns=list(columns),rows=list(rows),sources=list(sources))


def _evidence_appendix(findings, catalog, checks, role_log):
    result = []
    for f in findings:
        src = _sources(catalog,[f["source_id"]])[0]
        src["quote"] = f["quote"]
        result.append(_page(ROLES[f["role"]]["name"]+" · 원문 확인",f["claim"],sources=[src]))
    if checks:
        result.append(_page("계산·근거 감사","검산 가능 여부와 확인 결과",columns=["검사","결과","근거·차이"],
                            rows=[[r.get("name","검사"),LABEL.get(r.get("status"),r.get("status","")),r.get("detail","")] for r in checks]))
    if role_log:
        result.append(_page("조사 실행 기록","담당과 스킬별 수행 내역",columns=["담당","결과","적용 스킬","수행 내용"],
                    rows=[[r.get("name") or ROLES.get(r.get("id"),{}).get("name",""),LABEL.get(r.get("status"),r.get("status","")),
                           " · ".join(SKILLS.get(k,{}).get("name",k) for k in r.get("skills",[])),r.get("detail","")] for r in role_log if isinstance(r,dict)]))
    return result


def _place_case_findings(pages, findings, catalog):
    # Each lane gets at most one print annotation. Preserve complete claims, including qualifiers.
    lanes = ({"A10":5,"A06":2,"A07":3,"A08":4,"A09":4,"A11":4,"A01":2},
             {"A15":8,"A05":7,"A13":8,"A14":9,"A12":9,"A04":7,"A03":7},
             {"A20":13,"A16":13,"A17":6,"A22":14,"A21":14,"A02":14})
    for roles in lanes:
        candidates = [f for f in findings if f["role"] in roles and len(f["claim"].strip())<=240]
        if not candidates:
            continue
        f = min(candidates,key=lambda x:(list(roles).index(x["role"]),len(x["claim"])))
        page = pages[roles[f["role"]]-1]
        src = _sources(catalog,[f["source_id"]])[0]
        src["quote"] = f["quote"]
        page["body"].append("Codex 원문 검토 · "+f["claim"])
        # Link the exact supporting section even when it shares a filing URL with another citation.
        duplicate = next((i for i,s in enumerate(page["sources"]) if s["url"]==src["url"] and s.get("locator")==src.get("locator")),None)
        if duplicate is not None:
            page["sources"][duplicate] = src
        else:
            page["sources"].append(src)


def _sector_impact(model):
    """One company exposure per fiscal period. The computed change is already in the forecast where applicable."""
    rows, refs = [], []
    currency=model.get("currency","USD")
    for case in CASES:
        for q in model.get("scenarios",{}).get(case,{}).get("quarters",[]):
            s=q.get("sector_sensitivity")
            if not s:
                continue
            refs.extend(s.get("sources",[]))
            changes=[_number(s.get(key),2,1e6) for key in ("revenue_change","operating_income_change","pretax_income_change","net_income_change")]
            rows.append([LABEL[case],q["period"],s.get("observation_period","미확인"),*changes,
                         _number(s.get("value_per_share_change"),4),s.get("valuation_basis","미확인") if s.get("value_per_share_change") is not None else "주당가치 계산 보류"])
    columns=["경로","전망 분기","입력 관측기간","매출 Δ","영업이익 Δ","세전이익 Δ","순이익 Δ",f"주당 Δ({currency})","가치 기준"]
    return columns,rows,refs


def _sector_note(summary, profile):
    driver=summary.get("driver") or profile.get("shock")
    applied=summary.get("applied_periods",[])
    missing=", ".join(METRICS.get(k,k) for k in summary.get("missing",[]))
    if summary.get("status")=="conditional" and applied:
        return (f"연결 범위에서 {driver} 조건을 {len(applied)}개 분기에 적용했다. "
                f"첫 적용 분기는 {applied[0]}다. " + (f"다른 기간에는 {missing}을 확인하지 못했다." if missing else ""))
    return (f"연결 범위의 {driver or '업종 변수'} 효과는 산출을 보류했다. "
            f"추가로 확인할 입력은 {missing or '동일 기간의 업종별 노출'}이다.")


def _generic_pages(item, evidence, model, findings, catalog, checks, hard_fail):
    currency = model.get("currency") or "USD"
    scale = 1 if model.get("units","").startswith("USD millions") else 1e6
    money = lambda x: _number(x,1,scale)
    history_money = lambda x: _number(x,1,1e6)
    profile = PROFILES.get(model.get("profile"),{})
    pname = model.get("profile_name") or "업종 미확인"
    profile_kpi = profile.get("formula","사업부별 핵심 지표")
    demand, recognition = SECTOR_QUESTIONS.get(model.get("profile"),("고객 구매·공급계약","고객에게 통제권이 넘어가고 대금이 들어오는 시점은 언제인가?"))
    scenarios = {} if hard_fail else model.get("scenarios",{})
    projection = {} if hard_fail else model.get("sector_projection",{})
    history = model.get("history",{})
    quarters, years = history.get("quarters",[]), history.get("years",[])
    last = quarters[-1] if quarters else {}
    val = {"status":"withheld","reason":"독립 감사에서 불일치가 확인돼 가치평가를 보류했다."} if hard_fail else model.get("valuation",{})
    history_refs = [s for r in quarters+years for s in r.get("sources",[])]
    ref = lambda keys:_sources(catalog,keys)[:4]
    annual_sources = scenarios.get("base",{}).get("assumptions",{}).get("sources",[])
    actuals = ref((last.get("sources") or [])+history_refs[::-1])
    pages = []

    def thematic(title, roles, fallback, body=(), cols=(), rows=(), refs=()):
        hits = [f for f in findings if f["role"] in roles][:3]
        headline = hits[0]["claim"] if hits else fallback
        extra = [f["claim"] for f in hits[1:]]
        dedup = {s["url"]:s for s in [*ref(f["source_id"] for f in hits),*refs]}
        pages.append(_page(title,headline,[*extra,*body],cols,rows,list(dedup.values())[:4]))

    confirmed = [f for f in findings if f["role"] in {"A06","A07","A09","A13","A15","A17"}][:3]
    verdict = (f"조건부 주당가치는 {_number(val['value_per_share'],2)} {currency}다."
               if val.get("value_per_share") is not None and val.get("status")=="conditional" else "근거가 충분한 주당가치 범위는 아직 확정할 수 없다.")
    key_rows = [[ROLES[f["role"]]["name"],f["claim"]] for f in confirmed]
    if last:
        key_rows.append([last["date"]+" 결산 분기",f"매출 {history_money(last.get('revenue'))} · 영업이익 {history_money(last.get('operating_income'))}백만 {currency}"])
    closing = next((q for q in evidence.get("prices",[]) if q.get("date")==evidence["as_of"]),None)
    if closing:
        key_rows.append(["기준 거래일 종가",_number(closing.get("close"),2)+" USD · 사이트에 저장된 해당 거래일 종가"])
    multiple=evidence.get("valuation_as_of") or {}
    valuation_refs=[]
    if closing and multiple.get("price_date")==evidence["as_of"]:
        basis=multiple.get("per_fundamentals_date") or multiple.get("fundamentals_date")
        filed=multiple.get("per_fundamentals_filed") or multiple.get("fundamentals_filed")
        filing=multiple.get("per_fundamentals_source") or multiple.get("fundamentals_source")
        if multiple.get("per") is not None and basis and filed and filed<=evidence["as_of"]:
            key_rows.append(["후행 PER",f"{_number(multiple['per'],2)}배 · {multiple['price_date']} 종가 · TTM {basis} · {filed} 공시"])
            if filing:valuation_refs.append(dict(title="후행 PER 분모 공시",url=filing,published=filed,locator=basis))
            price_url=multiple.get("price_source") or closing.get("source") or ""
            if price_url.startswith("https://"):valuation_refs.append(dict(title="기준 거래일 시세",url=price_url,published=multiple["price_date"]))
        elif multiple.get("per_status"):
            key_rows.append(["후행 PER",multiple["per_status"]])
    pages.append(_page("투자 판단",f"{item.get('name') or item['ticker']} · {pname}",[verdict,
                       "다음 공시에서 확인할 항목 · " + profile["kill"] if profile else "공시에서 사업별 수익원을 확인해야 업종 가치평가 방식을 정할 수 있다."],
                       ["핵심 항목","조사 결과"],key_rows,[*valuation_refs,*ref(f["source_id"] for f in confirmed),*actuals][:4]))
    segments = model.get("segment_models",[])
    reported_segments = [r for r in evidence.get("segments",[]) if r.get("source") in catalog]
    segment_table = []
    for r in reported_segments[:7]:
        try:
            share = float(r["pct"])
        except (KeyError,TypeError,ValueError):
            continue
        if math.isfinite(share):
            segment_table.append([r.get("name","사업부"),r.get("period",""),f"{share:,.1f}%"])
    thematic("사업부와 수익 구조",{"A01","A06"},"확인한 사업 구조와 증권의 범위",
             [f"{item.get('name') or item['ticker']}의 상장 증권은 {item.get('kind') or '종류 확인 중'}이다."],
             ["공시 사업부","기간","매출 비중"] if segment_table else ["사업부","적용 모델","확인한 지표"],
             segment_table or [[r["name"],PROFILES.get(r.get("profile"),{}).get("name","분류 미확인"),
                               ", ".join(k["name"] for k in r.get("kpis",[])) or "원문 수치 미확인"] for r in segments],
             ref(r["source"] for r in reported_segments))
    thematic("고객 수요와 산업 변화",{"A07","A11"},"공시에서 회사의 최종 수요 노출을 계량할 근거가 부족하다.",
             [f"{pname}에서 수요를 설명할 지표는 {demand}다. 각 지표를 회사 실적에 적용하려면 노출된 고객·제품과 기간을 확인해야 한다."])
    kpis = model.get("sector_kpis") or []
    drivers = profile.get("drivers",{})
    thematic("핵심 영업지표와 경쟁",{"A08","A09","A11"},profile_kpi+"의 관측 결과",
             [f"적용한 업종 모형은 {pname}이다. " + ("핵심 입력은 "+", ".join(METRICS.get(k,k) for k in drivers)+"이다." if drivers else "")],
             ["핵심 지표","기간·범위","계산 결과"],
             [[k["name"],k.get("period",""),_number(k.get("value"),3)+" "+k.get("unit","")] for k in kpis] or
             [[profile_kpi,"측정 가능한 동일 기간","입력 자료 부족"]],
             ref([s for k in kpis for s in k.get("sources",[])]))
    thematic("인도·계약과 매출 전환",{"A10","A04"},"인도·검수나 서비스 제공 의무가 실제 매출로 전환되는 조건을 살폈다.",
             [recognition,"고객별 또는 상품별 금액을 확인한 경우에만 이 경로를 연결 매출에 반영한다."])
    thematic("최근 분기 실적과 회사 전망",{"A17"},f"최근 확인 가능한 결산 분기는 {last.get('date','미확인')}이다.",
             [f"표는 단일 분기 연결 실적이며 금액은 백만 {currency}다. 쓸 수 있는 회사 전망과 시장 예상은 출처와 대상 기간을 확인한 경우에만 표시한다."],
             ["분기말","매출","영업이익","순이익"],[[r["date"],*[history_money(r.get(k)) for k in ("revenue","operating_income","income")]] for r in quarters[-8:]],actuals)
    thematic("주석과 이익의 질",{"A04","A05"},"공시 이익에서 반복 비용과 일시적 항목을 구분할 원문을 검토했다.",
             [f"아래 매출과 영업이익은 연간 보고 실적, 단위는 백만 {currency}다. 영업이익률은 영업이익을 같은 기간 매출로 나눈 값이다."],
             ["결산일","연간 매출","영업이익","영업이익률"],
             [[r["date"],history_money(r.get("revenue")),history_money(r.get("operating_income")),
              _pct(r["operating_income"]/r["revenue"]) if r.get("operating_income") is not None and r.get("revenue") else "미확인"] for r in years],
             ref([s for y in years for s in y.get("sources",[])]))
    funding = {} if hard_fail else model.get("financing",{})
    funding_rows = [[r["period"],money(r.get("cfo")),money(r.get("ending")),money(r.get("shortfall"))] for r in funding.get("quarters",[])]
    fmissing = [METRICS.get(k,k) for k in funding.get("missing",[])]
    thematic("유동성·부채와 자금 부족 시점",{"A13","A15"},
             f"최소 운영현금 대비 최대 부족액은 {money(funding['shortfall'])}백만 {currency}다." if "shortfall" in funding else "분기별 자금 부족액 산출을 보류했다.",
             ["가용현금에 이자 차감 후 영업현금을 더하고 설비투자와 상환원금을 차감했다." if funding_rows else "추가 확인할 자료는 "+(", ".join(fmissing) or "차입 약정·만기표·최소 운영현금")+"이다."],
             ["분기",f"CFO(백만 {currency})","기말 현금","부족액"],funding_rows,ref(funding.get("sources",[])))
    contracts = [] if hard_fail else model.get("contracts",[])
    thematic("주식수와 자본배분",{"A12","A14"},"계약별 결제 조건을 확인한 증권에만 희석 효과를 반영한다.",
             ["기말 유통주식과 EPS용 가중평균은 측정 기간이 다르다. 공시상 발행 가능 한도와 현금 납입·발행 완료도 별개로 추적한다."],
             ["계약","결제","현금 변화","주식 변화"],
             [[c.get("id"),LABEL.get(c.get("status"),c.get("status")),money(c.get("changes",{}).get("cash")),
               _number(c.get("changes",{}).get("shares"),0)] for c in contracts[:7]],
             ref([s for c in contracts for s in c.get("sources",[])]))
    assumptions = [[LABEL[k],_pct(p.get("assumptions",{}).get("revenue_growth")),_pct(p.get("assumptions",{}).get("operating_margin"))]
                   for k in CASES if (p:=scenarios.get(k)) and p.get("years")]
    pages.append(_page("민감도 분석 가정","과거 성장률과 이익률에서 만든 조건부 시나리오" if assumptions else "연속 실적이나 핵심 입력이 부족해 수치 전망을 보류했다.",
                 ["같은 회계분기의 전년 대비 성장률과 관측 영업이익률 분포에서 보수·기준·낙관 값을 선택했다. 모델 가정을 기업 가이던스와 구분한다."] if assumptions else list(model.get("gaps",[]))[:3],
                 ["시나리오","매출 성장 가정","영업이익률 가정"],assumptions,ref(annual_sources)))
    if projection:
        pages[-1]["body"].append(_sector_note(projection,profile))
    base = scenarios.get("base",{})
    annual_rows = [[r.get("period") or r.get("year"),money(r.get("revenue")),money(r.get("operating_income"))] for r in base.get("years",[])]
    pages.append(_page("민감도 분석 결과","내부 가정을 적용한 분기별 매출과 영업이익" if base.get("quarters") else "민감도 계산에 필요한 입력이 부족하다.",
                 [f"금액은 백만 {currency}다. 연도별 기준 매출과 영업이익은 "+" · ".join(f"{y} {a} / {b}" for y,a,b in annual_rows)+"이다."] if annual_rows else [],
                 ["분기",f"매출(백만 {currency})","영업이익"],[[q["period"],money(q.get("revenue")),money(q.get("operating_income"))] for q in base.get("quarters",[])],ref(annual_sources)))
    vals = [[METRICS.get(k,k),_number(n,3)] for k,n in val.get("inputs",{}).items()]
    pages.append(_page("조건부 주당가치",verdict,
                 ["평가 방식은 "+str(val.get("method") or profile.get("valuation") or "미확인")+"이다.",
                  val.get("reason") or f"적용 기간은 {val.get('period','미확인')}이다. 표는 이 평가에 적용한 각 입력의 원단위 값이다."],
                 ["가치평가 입력","적용값(원래 단위)"],vals[:7],ref(val.get("sources",[]))))
    thematic("촉매와 반증 조건",{"A16","A20"},"다음 공시에서 핵심 가정의 변화를 확인한다.",
             [profile["kill"]+"를 점검한다." if profile else "새 공시의 사업 구성과 추정 가정 변화를 점검한다."],
             ["핵심 입력","입력 변화","업종 KPI 변화"],
             [[METRICS.get(row["driver"],row["driver"]),row["shock"],_number(row.get("change"),4)+" "+k["unit"]] for k in kpis for row in k.get("sensitivities",[])][:6],
             ref([s for k in kpis for s in k.get("sources",[])]))
    if projection and projection.get("applied_periods"):
        _,impact,keys = _sector_impact(model)
        first=projection["applied_periods"][0]
        if impact:
            p=pages[-1]
            p["body"].append(f"{first} 연결 기준, {projection['driver']} 조건에서 계산한 차이다. 손익 단위는 백만 {currency}이며 입증되지 않은 연결 단계는 미확인으로 표시했다.")
            p["columns"]=["경로","노출 관측기간","매출 차이","세전이익 차이","주당가치 차이"]
            p["rows"]=[[r[0],r[2],r[3],r[5],r[7]] for r in impact if r[1]==first]
            p["sources"]=list({(s["url"],s.get("locator")):s for s in [*p["sources"],*ref(keys)]}.values())[:4]
    gaps = list(model.get("gaps",[])) + list(evidence.get("gaps",[]))
    pages.append(_page("검산·출처·자료 한계","원문 대사 결과와 남은 자료를 함께 기록했다.",
                 [f"자료 기준일은 {evidence['as_of']} 미국 정규장 마감이다. 상세 근거에서 개별 자료의 발표일과 검토 기록을 열 수 있다.",*gaps[:2]],
                 ["검산","판정","결과·근거"],
                 [[c.get("name",""),LABEL.get(c.get("status"),c.get("status","")),c.get("detail","")] for c in checks[:6]],actuals))
    return pages


def build_spec(item, evidence, investigations, model, checks, role_log):
    """Only independently supported statements and accepted model outputs enter the reader view."""
    as_of, ticker = evidence["as_of"], item["ticker"]
    catalog = _catalog(evidence)
    investigations = investigations or {}
    findings = _reviewed(investigations,catalog)
    checks = checks or model.get("checks",[])
    hard_fail = any(c.get("status") in {"fail","failed","error","rejected"} for c in checks)
    val = model.get("valuation",{})
    is_case = (ticker=="FSLR" and as_of==CUTOFF and not hard_fail and val.get("status")=="conditional"
               and val.get("as_of")==as_of and all(k in val for k in CASES))
    if is_case:
        try:
            fixture, saved_model = publication_inputs(evidence, model, catalog)
        except (KeyError, IndexError, TypeError, ValueError, OSError, ArithmeticError) as exc:
            checks = [dict(name="발행사 사례 원장 대사", status="fail", detail=f"사례 전망과 주당가치 발행 보류 · {exc}"), *checks]
            is_case, hard_fail = False, True
    appendix = _evidence_appendix(findings,catalog,checks,role_log or [])
    coverage = []
    for n in evidence.get("note_inventory",[]):
        coverage.append([n.get("form","공시"),n.get("accession",""),n.get("state",""), " · ".join(n.get("notes",[])) or "주석 표제 미확인"])
    for r in evidence.get("exhibits",[]):
        coverage.append(["첨부계약",r.get("accession",""),r.get("status",""),r.get("title","")])
    if coverage:
        appendix.append(_page("주석과 첨부계약 검토 범위","공시별 주석 표제와 실제 확인한 계약 범위",
                              columns=["자료","공시 식별자","확인 상태","검토 범위"], rows=coverage))
    if evidence.get("gaps"):
        appendix.append(_page("자료 수집 범위","기준시점까지 확인한 자료의 한계",evidence["gaps"]))
    gaps = [[ROLES[r]["name"],g] for r,out in investigations.items() if r in ROLES and isinstance(out,dict)
            for g in out.get("gaps",[]) if isinstance(g,str) and g.strip()]
    if gaps:
        appendix.append(_page("독립 조사에서 남은 질문","원자료의 범위·정의 또는 공개시점 추가 확인 대상",
                              columns=["담당","미해결 사항"],rows=gaps))
    comparison = []
    if is_case:
        pages = case_pages(as_of, fixture, saved_model)
        _place_case_findings(pages,findings,catalog)
        comparison = case_comparison(as_of, fixture, saved_model)
        appendix = [_page("퍼스트솔라 보고서의 계산 기준","기준일을 고정한 발행사 사례와 독립 조사 결과",
                        ["본문의 출하·매출·공제 가정은 11월 19일 사례 원장에 고정한 자체 조건이다. 각 경로의 숫자는 Python 계산 결과다.",
                         f"아래 Codex 조사 기록에서 원문 대조를 통과한 주장은 {len(findings)}건이다."]),
                    *case_tables(as_of, fixture, saved_model),*appendix]
    else:
        pages = _generic_pages(item,evidence,model,findings,catalog,checks,hard_fail)
        if not hard_fail:
            projection=model.get("sector_projection",{})
            columns,rows,refs=_sector_impact(model)
            if projection:
                appendix.append(_page("업종 변수의 분기별 영향",_sector_note(projection,PROFILES.get(model.get("profile"),{})),
                    ["입력의 관측 기간과 적용 분기를 나란히 적었다. 연결 기준 손익의 변화는 백만 "+model.get("currency","USD")+
                     ", 주당가치 변화는 주당 기준이다. 매출·영업이익 변화는 수치 적용이 가능한 시나리오 전망에 이미 포함돼 있다.",
                     projection.get("basis","")],columns,rows,_sources(catalog,refs)))
            for k in CASES:
                p = model.get("scenarios",{}).get(k,{})
                periods = p.get("quarters",[])+p.get("years",[])
                if periods:
                    appendix.append(_page(LABEL[k]+" 시나리오 전체 전망","분기별 조건부 추정 및 연간 합계",
                        columns=["기간","매출(백만 "+model.get("currency","USD")+")","영업이익"],
                        rows=[[r["period"],_number(r.get("revenue"),1,1e6),_number(r.get("operating_income"),1,1e6)] for r in periods],
                        sources=_sources(catalog,p.get("assumptions",{}).get("sources",[]))))
    consensus = [r for r in evidence.get("consensus", []) if r.get("asof") and str(r["asof"])[:10] <= as_of]
    if consensus:
        refs = {u:dict(title=r["provider"],url=u,published=r["asof"])
                for r in consensus for u in r["metric_sources"].values()}
        comparisons = [_consensus_revenue_comparison(r,as_of) for r in consensus]
        cross_rows = [entry for records,_ in comparisons for entry in records]
        cross_refs = [source for _,sources in comparisons for source in sources]
        revenue_cells = []
        for row,(observations,_) in zip(consensus,comparisons):
            if observations:
                revenue_cells.append(" / ".join(f"{o[4]} {o[1]} {o[2]}" for o in observations))
            else:
                revenue_cells.append(_number(row.get("revenue"),1,1e6))
        notes = ["금액은 백만 단위다. 예상 PER은 제공처가 해당 회계연도의 추정 이익에 대해 발표한 선행 배수다. 발표된 EBIT와 공시 영업이익의 정의는 다를 수 있다."]
        if cross_rows:
            notes.append("제공처 차이가 있는 매출 칸은 각 원문의 통화와 단위 금액을 표시한다. 보류한 값은 계산에서 제외했다.")
            notes.extend(dict.fromkeys(o[5] for o in cross_rows if o[5]))
        appendix.append(_page("애널리스트 컨센서스","기준시점에 공개된 회계연도별 평균 추정",
                        notes,
                        ["회계연도","통화","매출","영업손익·EBIT","순이익","예상 PER"],
                        [[r.get("period_label") or f"FY{r['year']}",r["currency"],revenue,*[_number(r.get(k),1,1e6) for k in ("operating_income","net_income")],
                         _number(r.get("per"),2)] for r,revenue in zip(consensus,revenue_cells)],list({s["url"]:s for s in [*refs.values(),*cross_refs]}.values())))
        if not is_case:
            pages[5]["body"].append("회계연도별 애널리스트 컨센서스는 실적 전망 표에 표시했다.")
            pages[10]=appendix[-1]
        if cross_rows:
            appendix.append(_page("예상 매출의 제공처별 원값","회계기간별 집계 차이와 지표 채택 여부",
                                  columns=["회계기간","제공처","원값·원통화","자료일","사용 여부","차이 사유"],
                                  rows=cross_rows,sources=list({s["url"]:s for s in cross_refs}.values())))
        if any(r.get(k) is not None for r in consensus for k in ("forward_per","forward_pbr","forward_psr")):
            appendix.append(_page("컨센서스 기준 선행 밸류에이션","기준 거래일 종가 및 공개 추정 분모",
                ["직접 계산한 배수에는 계산 종가일이 적용된다. 제공처가 발표한 배수에는 제공처 관측일을 함께 표시했다."],
                ["회계연도","계산 종가일","선행 PER","선행 PBR","선행 PSR"],
                [[r.get("period_label") or f"FY{r['year']}",r.get("price_date") or "미확인",*[
                    _number(r.get(k),2)+(f" · 제공처 {(r.get('metric_dates') or {}).get(k) or r.get('asof') or '기준일 미확인'}"
                    if r.get(k) is not None and "제공사" in (r.get("metric_basis") or {}).get(k,"") else "") for k in ("forward_per","forward_pbr","forward_psr")]]
                 for r in consensus],list(refs.values())))
    elif not is_case:
        pages[10]=_page("애널리스트 컨센서스","이 기준시점에 공개된 애널리스트 추정치를 확보하지 못했다.")
    return dict(title=f"{item.get('name') or ticker} 투자 리포트",ticker=ticker,name=item.get("name") or ticker,
                as_of=as_of,pages=pages,comparison=comparison,audit_trail=appendix,publication_checks=checks)
