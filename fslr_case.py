"""Reproducible FSLR initiation at the November 19 close, in USD millions and GW."""
import hashlib
import json
import math
from pathlib import Path

CUTOFF = "2026-11-19"
SOURCE = Path(__file__).parent / "data" / "report_sources" / "FSLR_2026-11-19.json"
CASES = ("bear", "base", "bull")
LABELS = {"bear": "보수", "base": "기준", "bull": "낙관"}


def case_evidence(as_of, fixture=None):
    if str(as_of) != CUTOFF:
        return {}
    data = fixture if fixture is not None else json.loads(SOURCE.read_text(encoding="utf-8"))
    dated = {s["id"]: s["published"] for s in data["sources"]}
    if data["as_of"] != CUTOFF or any(d > CUTOFF for d in dated.values()):
        raise ValueError("FSLR 원자료와 보고서 기준시점이 일치하지 않습니다.")
    if any(f["source"] not in dated or not f["locator"] for f in data["facts"].values()):
        raise ValueError("FSLR 원자료에서 표 위치를 확인할 수 없습니다.")
    return data


def _material_inputs(fixture):
    """Inputs behind the dated narrative, excluding editorial changes to source excerpts."""
    return {
        "issuer": [fixture[k] for k in ("ticker", "cik", "as_of", "cutoff")],
        "sources": sorted((s["id"], s["url"], s["published"]) for s in fixture["sources"]),
        "facts": {k: [r[field] for field in ("value", "unit", "period", "source")]
                 for k, r in fixture["facts"].items()},
        "history": fixture["history"],
        "assumptions": fixture["assumptions"],
    }


# The published Korean narrative also contains figures transcribed from the filings.
# Revised material inputs require a corresponding revision to those passages.
NARRATIVE_INPUTS = "ea40f947adfbbf97ea72b01b647e9e12fbcc4a7930bcbc668945cec525a5df4e"


def publication_inputs(evidence, model, catalog):
    """Reconcile the saved evidence and approved model before using the dated narrative."""
    snapshot = evidence.get("case_fixture")
    fixture = case_evidence(evidence["as_of"], fixture=snapshot)
    observations = evidence.get("observations")
    if snapshot is None and not observations:
        raise ValueError("이전 작업에서 수집한 발행사 원자료가 없어 수치를 대조할 수 없다.")
    if observations is not None:
        if any(observations.get(k) != r for k, r in fixture["facts"].items()):
            raise ValueError("수집 당시 발행사 관측값이 사례 원장과 다르다.")
    # Source passages and locators must come from this job even for legacy archives.
    sources = [catalog[s["id"]] for s in fixture["sources"]]
    fixture = {**fixture, "sources": sources}
    inputs = json.dumps(_material_inputs(fixture), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if hashlib.sha256(inputs.encode("utf-8")).hexdigest() != NARRATIVE_INPUTS:
        raise ValueError("수집된 재무·출처·시나리오 중 사례 본문에 인용한 입력이 달라졌다.")
    calculated = case_model(evidence["as_of"], fixture=fixture)
    saved = evidence["case_model"]
    if any(saved.get(k) != v for k, v in calculated.items()):
        raise ValueError("저장된 사례 모델이 수집 당시 원자료에서 다시 계산한 값과 다르다.")
    if (model.get("scenarios") != saved["scenarios"] or model.get("case_kpis") != saved["sector_kpis"]
            or any(model.get("valuation", {}).get(k) != v for k, v in saved["valuation"].items())):
        raise ValueError("독립 감사에 제출된 전망 또는 주당가치와 사례 모델이 다르다.")
    for price in evidence.get("prices", []):
        if price.get("date") == evidence["as_of"] and price.get("close") != saved["valuation"]["close"]:
            raise ValueError("수집한 기준일 종가와 사례 모델의 종가가 다르다.")
    return fixture, saved


def _scenario(v, settings, name):
    a = settings[name]
    c = settings["common"]
    step = {"bear": 0, "base": .5, "bull": 1}[name]
    def guide(metric, fraction=step):
        return v[metric + "_lo"] + fraction * (v[metric + "_hi"] - v[metric + "_lo"])

    volume_26 = guide("vol")
    sales_26 = guide("sales")
    profit_26 = guide("gp") - guide("opex", 1 - step)
    asp = guide("sales", .5) / guide("vol", .5) / 1000 + a["asp_shift"]
    # Gross profit already includes credits. Add the credits back only to infer pre-credit unit cost.
    unit_cost = (guide("sales", .5) - guide("gp", .5) + guide("credit", .5)) / guide("vol", .5) / 1000 + a["extra_unit_cost"]
    credit_rate = a["fully_us"] * v["full_credit"] + a["finish_us"] * v["finish_credit"]
    cash = v["cash"]
    grants = v["grant_current"] + v["grant_long"]
    assets, liabilities, equity = v["assets"], v["liabilities"], v["equity"]
    last_sales = v["sales"]
    quarters = []
    for year, q in [(2026, 4)] + [(y, i) for y in (2027, 2028) for i in range(1, 5)]:
        if year == 2026:
            volume = guide("q4_vol")
            revenue = sales_26 - v["sales9"]
            operating = profit_26 - v["op9"]
            capex = guide("capex", 1 - step) - v["capex"]
        else:
            volume = a[f"volume_{year % 100}"] * c["seasonality"][q-1]
            revenue = volume * asp * 1000
            operating = volume * (asp - unit_cost + credit_rate) * 1000 - a["opex_m"] / 4
            capex = a["annual_capex_m"] / 4
        earned = volume * credit_rate * 1000
        collections = grants * a["grant_collection_rate"]
        grants += earned - collections
        net = operating - max(0, operating) * c["tax_rate"]
        trade_wc = (revenue - last_sales) * c["working_capital_per_sales_change"]
        cfo = net + v["da"] / 3 - trade_wc - earned + collections
        principal = v["debt"] if (year, q) == (2027, 3) else 0
        opening = cash
        cash += cfo - capex - principal
        # Aggregate working capital as a net operating asset. Hold other positions at their last filed values.
        assets += cash-opening + trade_wc + earned-collections + capex-v["da"]/3
        liabilities -= principal
        equity += net
        quarters.append(dict(period=f"{year}Q{q}", volume=volume, revenue=revenue, operating_income=operating,
                             net_income=net, eps=net/v["diluted_shares"], credit=earned, collections=collections,
                             grant_receivable=grants, cfo=cfo, capex=capex, principal=principal, opening_cash=opening,
                             ending_cash=cash, assets=assets, liabilities=liabilities, equity=equity,
                             funding_gap=max(0, c["liquidity_floor_m"]-cash)))
        last_sales = revenue
    years = []
    for year in (2026, 2027, 2028):
        group = [r for r in quarters if r["period"].startswith(str(year))]
        row = {key: sum(x[key] for x in group) for key in ("volume", "revenue", "operating_income", "net_income", "cfo", "capex")}
        if year == 2026:
            row["volume"] = volume_26
            for key, actual in (("revenue","sales9"), ("operating_income","op9"), ("net_income","net9"), ("cfo","cfo"), ("capex","capex")):
                row[key] += v[actual]
        row.update(year=year, period=f"FY{year}", eps=row["net_income"]/v["diluted_shares"])
        row.update({k:group[-1][k] for k in ("ending_cash","assets","liabilities","equity")})
        years.append(row)
    price = years[1]["eps"] * a["pe"]
    return dict(quarters=quarters[:8], years=years,
                assumptions={**a, **c, "asp_usd_w":asp, "cost_usd_w":unit_cost, "credit_usd_w":credit_rate},
                price=price, upside=price/v["close"]-1)


def case_model(as_of, fixture=None):
    e = case_evidence(as_of, fixture=fixture)
    if not e:
        return {}
    v = {k:f["value"] for k,f in e["facts"].items()}
    paths = {k:_scenario(v,e["assumptions"],k) for k in CASES}
    freeze_inputs = {**e["assumptions"], "bear":{**e["assumptions"]["bear"], "grant_collection_rate":0}}
    freeze = _scenario(v,freeze_inputs,"bear")
    shortage = next((q for q in freeze["quarters"] if q["funding_gap"]>0), None)
    midpoint = paths["base"]
    per_cent = midpoint["years"][1]["volume"] * 10 * (1-e["assumptions"]["common"]["tax_rate"]) / v["diluted_shares"]
    annual_checks = [abs(sum(q["revenue"] for q in p["quarters"][1:5])-p["years"][1]["revenue"]) < 1e-7 for p in paths.values()]
    cash_checks = [math.isclose(q["opening_cash"]+q["cfo"]-q["capex"]-q["principal"],q["ending_cash"],abs_tol=1e-7)
                   for p in paths.values() for q in p["quarters"]]
    balance_checks = [math.isclose(q["assets"],q["liabilities"]+q["equity"],abs_tol=1e-7)
                      for p in paths.values() for q in [*p["quarters"],*p["years"]]]
    checks = {
        "reported_balance": math.isclose(v["assets"], v["liabilities"]+v["equity"],abs_tol=.001),
        "reported_cash": math.isclose(v["cash_begin"]+v["cfo"]+v["cfi"]+v["cff"]+v["fx"],v["cash_end"], abs_tol=.001),
        "reported_eps": round(v["net"]/v["diluted_shares"],2)==v["reported_eps"],
        "annual_rollup": all(annual_checks), "scenario_cash": all(cash_checks), "scenario_balance": all(balance_checks),
    }
    if not all(checks.values()):
        raise ValueError("FSLR 모델 대사 실패: " + ", ".join(k for k,ok in checks.items() if not ok))
    return dict(currency="USD", units="USD millions; GW; EPS USD/share", scenarios=paths,
                valuation={"method":"FY2027 자체 추정 희석 EPS × 조건부 PER", "as_of":CUTOFF,"close":v["close"],
                           **{k:paths[k]["price"] for k in CASES},"eps_per_cent":per_cent},
                sector_kpis={"contract_usd_w":v["contract_value"]/v["backlog"]/1000,
                             "sales_usd_w":v["sales"]/v["sold"]/1000, "backlog_gw":v["backlog"],
                             "simple_fcf_m":v["cfo"]-v["capex"], "op_ex_cost_grants_m":v["op"]-v["cost_grants"]},
                collection_stress={"collection_rate":0, "first_shortage":shortage,
                                   "ending_cash":freeze["quarters"][-1]["ending_cash"]}, checks=checks)


def _page(sources, ids, title, headline, body, columns, rows, chart=None):
    return dict(title=title, headline=headline, body=body, columns=columns, rows=rows,
                sources=[sources[i] for i in ids.split()], **({"chart":chart} if chart else {}))


def _chart(title, unit, labels, values):
    return dict(title=title, unit=unit, labels=labels, values=values)


def case_pages(as_of, fixture=None, model=None):
    e = case_evidence(as_of, fixture=fixture)
    if not e:
        return []
    m = model if model is not None else case_model(as_of, fixture=e)
    v = {k:f["value"] for k,f in e["facts"].items()}
    s = {x["id"]:{**x,"locator":x["section"]} for x in e["sources"]}
    cases, val, kpi = m["scenarios"], m["valuation"], m["sector_kpis"]
    base = cases["base"]
    def page(ids,*args):
        return _page(s,ids,*args)
    def money(value):
        return f"{value:,.1f}"
    def price(value):
        return f"${value:,.2f}"
    cash_liquid = v["cash"] + v["securities"]
    grant_stock = v["grant_current"]+v["grant_long"]
    printed_value = f"{price(val['bear'])}~{price(val['bull'])}"
    pages = [
        page("q3 ir stock","계약 물량은 남아 있다. 현금 회수가 관건이다",
             "수주잔고 44.0GW가 뒷받침하는 것은 인도 기회다. 주당이익은 미국산 적격 판매 비중에, 현금흐름은 공제 회수 시점에 달려 있다.",
             [f"11월 19일 종가는 {price(v['close'])}다. FY2027 기준 주당가치 {price(val['base'])}는 종가보다 {base['upside']*100:.1f}% 높다. 판매량과 배수까지 바꾸면 조건부 범위는 {printed_value}다.",
              "관찰 판단을 유지한다. 4분기 판매가 회사 범위에 들고 영업현금흐름이 회복되면 이익의 지속성을 재평가할 수 있다. 가장 큰 위험은 출하 지연과 공제 회수 지연이 함께 발생하는 경우다."],
             ["투자 논점","확인한 근거","다음 확인 항목"],
             [["판매의 가시성","9월 말 계약 44.0GW·135억 달러","계약 취소·인도 시점 변경"],["정책 의존도","3분기 원가 차감 보조금 638.0백만 달러","미국 전공정 적격 판매량"],["현금 전환","9개월 순이익 1,340.3, 영업현금 −402.7백만 달러","보조금채권·재고·매출채권 회수"]]),
        page("fy q3","모듈 한 장이 매출이 되는 시점","퍼스트솔라는 박막 CdTe 모듈을 설계·제조·판매한다. 고객이 계약 장소에서 통제권을 넘겨받을 때 대체로 매출을 인식한다.",
             ["발전사업자·전력회사·발전소 개발사가 고객이다. 미국·인도·말레이시아·베트남의 생산 공정은 판매 지역 및 공제 요건과 결합된다.",
              "계약금은 인도 전까지 부채다. 기초 선수금에서 당기 매출로 전환된 금액을 당기 현금 유입으로 더하면 영업현금을 과대평가한다."],
             ["2026년 9개월","백만 달러","분석 의미"],[["기초 계약부채",money(v["prior_deferred"]),"이미 받거나 청구한 이연 수익"],["기초 잔액에서 인식한 매출",money(v["deferred_recognized"]),"당기 매출 중 선행 계약분"],["기말 계약부채",money(v["deferred"]),"남은 수행의무와 수령 시점 확인"],["계약부채 순변동",money(v["deferred"]-v["prior_deferred"]),"현금 수령액 단독 추정은 보류"]]),
        page("eia steo q3 ir","미국 설치 수요는 고객 일정으로 확인한다","EIA는 11월 10일 미국 전력부문 발전량이 올해 2.7% 늘 것으로 전망했다. 퍼스트솔라가 매출을 얻으려면 고객의 계통연결·인도 일정이 집행돼야 한다.",
             ["EIA는 전망 기간 발전량 증가의 대부분이 대규모 태양광에서 올 것으로 봤다. 실제 2026년 9월까지 신규 대규모 태양광 용량의 16% 이상에 가동 중인 저장장치가 병설됐다. 후자는 전체 누적 설비의 비율과 분모가 다르다.",
              "모듈의 경쟁력은 프로젝트 수명, 보증 및 인도 신뢰성에 달려 있다. 고객의 자금조달·허가 지연이 계약 이연과 선수금 반환으로 이어지는지 확인한다."],
             ["관측 대상","기준","회사 손익에 연결되는 조건"],[["발전소 수요","EIA 신규 설비, 2026년 1~9월","허가·계통연결 이후 고객이 인수"],["대체 기술","결정질 실리콘과 CdTe 박막","가격과 성능보증을 함께 비교"],["생산 확장","사우스캐롤라이나 1단계 9월 개시","해외 착수·미국 마감 물량의 실판매"],["다음 이정표","2단계는 2027년 중반 회사 예상","상업 가동과 고객 인도 확인"]]),
        page("q3","생산은 늘고 판매는 줄었다","3분기 생산량은 4.3GW, 판매량은 4.1GW였다. 전년 같은 분기는 생산 3.6GW, 판매 5.3GW였다.",
             [f"당기 연결 매출을 판매량으로 나눈 값은 {kpi['sales_usd_w']*100:.1f}센트/W다. 매출에 계약 해지 관련 수익 등이 들어갈 수 있어 순수 모듈 실현단가로 단정하기 어렵다.",
              "해외 생산 개시 후 미국에서 마감하는 모듈의 예상 공제는 약 7센트/W, 미국 전공정 모듈은 최대 약 17센트/W다. 두 공정의 물량을 하나의 공제율로 처리하면 손익 민감도가 왜곡된다."],
             ["지표","2025년 3분기","2026년 3분기"],[["생산량(GW)","3.6","4.3"],["판매량(GW)","5.3","4.1"],["생산−판매(GW)","−1.7","+0.2"],["총이익률",f"{100*v['prior_gp']/v['prior_sales']:.1f}%",f"{100*v['gp']/v['sales']:.1f}%"]],
             _chart("생산량과 고객 판매량","GW",["25Q3 생산","25Q3 판매","26Q3 생산","26Q3 판매"],[3.6,5.3,4.3,4.1])),
        page("q3 q2","계약잔고 135억 달러를 읽는 방법",f"135억 달러 ÷ 440억 W = {kpi['contract_usd_w']*100:.1f}센트/W. 이는 2030년까지 인식할 계약의 평균 대가다.",
             ["Q2 말 45.1GW에서 Q3 말 44.0GW로 줄었다. 전체 분기 판매 4.1GW에는 잔고와 범위가 다른 물량이 들어갈 수 있어, 잔고 감소분만으로 신규 수주를 역산할 수 없다.",
              "인도 시점, 기술 개선, 운임, 원자재, 미국 생산·관세 조건에 따라 실제 대가는 달라진다. 지급 담보가 충분하지 않은 인도 고객 계약은 이 잔고에서 제외했다."],
             ["거래 조건","공시·계산","모델 처리"],[["계약 물량 / 대가","44.0GW / 135억 달러","실현단가의 참고치"],["기술 조건 조정 대상","20.0GW",f"총 잔고의 {100*v['adjustable_volume']/v['backlog']:.1f}%"],["기술 개선 잠재 추가 대가","최대 5억 달러","실현 조건부. 기준 매출에 별도 가산하지 않음"],["일부 무역정책 관련 해지","귀책 없는 취소·예치금 반환 가능","다음 공시에서 계약·선수금 함께 조사"]]),
        page("q3 h1 q1 fy nine24","실적의 궤적과 매출 가이던스","2025년 매출은 52.19억 달러였다. 2026년 10월 회사가 제시한 연간 매출은 46억~49억 달러로, 전년 실적을 밑돈다.",
             ["연간 매출/영업이익은 2023년 3,318.6/857.3, 2024년 4,206.3/1,394.4, 2025년 5,219.4/1,596.9백만 달러였다. 아래 4분기 단독 실적은 각 연간 실적에서 9개월 누적치를 차감했다.",
              "직전 연간 매출 가이던스는 49억~52억 달러, 판매량은 17.0~18.2GW였다. 10월에 판매량을 16~17GW로 낮추면서 총이익 범위는 유지했다."],
             ["실적 분기","매출(백만 달러)","영업이익(백만 달러)"],[[p,money(r),money(o)] for p,r,o,_ in e["history"]["quarters"]]),
        page("q3 ir","보조금을 빼면 3분기 영업이익은 적자다","3분기 영업이익은 546.1백만 달러다. 매출원가 차감 정부보조금 638.0백만 달러를 되돌리면 −91.9백만 달러가 된다.",
             ["여기서 제거한 금액은 주석 5의 수익 관련 정부보조금 중 매출원가 항목이다. 45X 단일 공제의 정확한 금액과 기타 비용에서 차감된 보조금을 분리한 지표는 아니다.",
              "회사 가이던스의 총이익은 이미 45X를 포함한다. 미국산 물량의 공제를 다시 더하지 않는다. 9개월간 2025년 공제 양도 잔금 95.2백만 달러와 2024년 공제 환급 117.6백만 달러가 현금으로 들어왔다."],
             ["백만 달러","2025년 3분기","2026년 3분기"],[["보고 영업이익",money(v["prior_op"]),money(v["op"])],["원가에서 차감된 보조금",money(v["prior_cost_grants"]),money(v["cost_grants"])],["보조금 차감 후 영업이익",money(v["prior_op"]-v["prior_cost_grants"]),money(kpi["op_ex_cost_grants_m"])],["보고 순이익",money(v["prior_net"]),money(v["net"])]]),
        page("q3","흑자에서 현금 유출로 이어진 경로","9개월 영업현금흐름은 −402.7백만 달러다. 유형자산 취득 434.7백만 달러를 차감하면 단순 잉여현금흐름은 −837.4백만 달러다.",
             [f"9월 말 현금·현금성자산과 제한 없는 시장성증권 합계 {money(cash_liquid)}백만 달러에서 차입금 {money(v['debt'])}백만 달러를 차감하면 {money(cash_liquid-v['debt'])}백만 달러다. 이 계산에는 제한현금과 재활용 신탁자산을 넣지 않았다.",
              "현금흐름표의 정부보조금채권 변동은 −1,285.8백만 달러다. CFO에는 영업 이자·운전자본 변동이 이미 들어 있다. 인도 후 매출채권 수금, 재고 회전, 공제 환급은 서로 다른 현금화 경로다."],
             ["9개월 현금 항목","백만 달러","출처 행"],[["순이익",money(v["net9"]),"연결 현금흐름표 기초 손익"],["정부보조금채권 변동",money(v["grant_cash"]),"영업자산 변동"],["매출채권 / 재고 변동",f"{money(v['ar_cash'])} / {money(v['invent_cash'])}","영업자산 변동"],["영업현금−유형자산 취득",money(kpi["simple_fcf_m"]),"영업현금과 투자현금의 자산취득 행"]]),
        page("q3 ir stock","자사주 승인과 실제 주식수를 구별한다","10월 이사회가 승인한 매입 한도는 5억 달러다. 공시는 시기나 물량을 확약하지 않아 전망 분모에는 매입 효과를 넣지 않았다.",
             [f"3분기 순이익 {money(v['net'])}백만 달러 ÷ 희석 가중평균 {v['diluted_shares']:.3f}백만 주 = {price(v['net']/v['diluted_shares'])}. 기말 유통주식수와 기간 평균 주식수는 용도가 다르다.",
              "미국 회전신용계약의 총 한도는 15억 달러다. 미사용 한도와 현금을 합산하지 않았다. 9월 말 유동차입금은 107.7백만 달러, 비유동차입금은 0이었다. 약정별 실가용액과 미래 행사·가득 주식수는 별도 확인 대상이다."],
             ["주식수 기준","백만 주","해석"],[["9월 말 실제 유통",f"{v['ending_shares']:.6f}","시가총액 참고 분모"],["기본 가중평균",f"{v['basic_shares']:.3f}","분기 기본 EPS"],["희석 가중평균",f"{v['diluted_shares']:.3f}","분기 희석 EPS"],["두 평균의 차이",f"{v['diluted_shares']-v['basic_shares']:.3f}","미래 계약 전체의 희석량과는 별도"]]),
    ]
    # Q3 comparisons and annual outlook appear together on page 6.
    pages[5]["sources"].insert(1,s["ir"])
    pages.extend(_forecast_pages(e,v,s,m))
    pages[7]["chart"] = _chart("2026년 1~9월 이익과 현금", "백만 달러",
                               ["순이익","영업현금","영업현금−설비투자"], [v["net9"],v["cfo"],kpi["simple_fcf_m"]])
    pages[11]["chart"] = _chart("시나리오별 주당가치와 기준일 종가", "달러",
                                ["보수","기준","낙관","11월 19일 종가"], [val[k] for k in CASES]+[v["close"]])
    return pages


def _forecast_pages(e,v,s,m):
    paths, val = m["scenarios"], m["valuation"]
    b = paths["base"]
    a = b["assumptions"]
    def page(ids,*args):
        return _page(s,ids,*args)
    def items(attr, digits=1, mult=1):
        return [f"{paths[k]['assumptions'][attr]*mult:,.{digits}f}" for k in CASES]
    rows = []
    for i,q in enumerate(b["quarters"]):
        rows.append([q["period"],f"{q['volume']:.2f}",f"{q['revenue']:,.0f}",f"{q['operating_income']:,.0f}",
                     f"{q['cfo']:,.0f}", f"{q['ending_cash']:,.0f}"])
    annual = []
    for i in range(3):
        annual.append("FY" + str(2026+i) + " " + " / ".join(f"{paths[k]['years'][i]['eps']:.2f}" for k in CASES))
    q4 = b["quarters"][0]
    quarter_capex = q4["capex"]
    risk = {k:min(q["ending_cash"] for q in paths[k]["quarters"]) for k in CASES}
    shortage = m["collection_stress"]["first_shortage"]
    stress_text = (f"보수 경로에서 보조금채권 회수가 완전히 멈추면 {shortage['period']} 기말 현금은 {shortage['ending_cash']:,.0f}백만 달러다. "
                   f"최소 현금 500백만 달러를 지키려면 {shortage['funding_gap']:,.0f}백만 달러가 필요하다."
                   if shortage else "보수 경로의 회수 중단에서도 8분기 동안 최소 현금을 유지한다.")
    return [
        page("ir q3","가정을 바꾸면 단가·공제·영업이익이 함께 움직인다",
             "2026년 4분기는 연간 가이던스와 이미 공시한 9개월 실적의 차액으로 추정한다. 2027년부터 판매량과 W당 단위경제를 직접 계산한다.",
             [f"기준 2026년 매출은 4,750백만 달러, 총이익은 2,500백만 달러다. 45X 2,130백만 달러를 감안한 공제 전 단위원가는 (4,750−2,500+2,130) ÷ 16.5GW = {a['cost_usd_w']*100:.2f}센트/W다. 이는 공장별 실제 원가와 구별한 연결 추정치다.",
              "전망 영업이익은 판매량 × (단가−공제 전 원가+적격 공제)−영업비용이다. 전공정·마감공정의 17·7센트/W를 각각 적용한다. 추정 세율 10%, 이자 등 영업외 순손익 0, 주식수는 최근 희석 평균으로 고정한다."],
             ["2027년 자체 가정","보수","기준","낙관"],
             [["판매량(GW)",*items("volume_27")],["판가 / 공제 전 원가(센트/W)",*[f"{paths[k]['assumptions']['asp_usd_w']*100:.2f} / {paths[k]['assumptions']['cost_usd_w']*100:.2f}" for k in CASES]],
              ["미국 전공정 / 미국 마감 비중(%)",*[f"{paths[k]['assumptions']['fully_us']*100:.0f} / {paths[k]['assumptions']['finish_us']*100:.0f}" for k in CASES]],
              ["평균 공제(센트/W)",*items("credit_usd_w",2,100)],["연간 영업비용(백만 달러)",*items("opex_m")],
              ["2028년 판매량(GW)",*items("volume_28")]]),
        page("q3 ir","향후 여덟 분기의 판매·영업이익·현금",
             f"기준 4분기 매출은 {q4['revenue']:,.1f}백만 달러다. 판매량 4.8GW는 회사가 제시한 4.3~5.3GW의 중간값이다.",
             [f"아래 금액 단위는 백만 달러다. 2027년 이후 연 판매를 분기별 21·23·25·31%로 배분했다. 4분기 설비투자 {quarter_capex:,.1f}백만 달러는 연간 중간값에서 9개월 집행액을 차감한 값이다.",
              "현금 모형은 순이익에 9개월 평균 분기 감가상각을 더하고, 매출 증감의 25%를 운전자본에 반영한다. 기초 정부보조금채권의 30%를 매분기 회수하고 새 공제는 당기 미수금으로 잡는다. 유동부채 중 차입 107.7백만 달러를 2027Q3에 상환한다. 실제 수금일·상환일·세금 지급은 달라질 수 있다."],
             ["분기","판매 GW","매출","영업이익","CFO","기말현금"],rows),
        page("q3 ir stock","현재 주가에는 어느 정도 이익이 필요한가",
             f"종가 {v['close']:.2f}달러를 PER 10배로 지지하려면 EPS {v['close']/10:.3f}달러가 필요하다. 기준 2027년 추정은 {b['years'][1]['eps']:.2f}달러다.",
             ["FY2027의 희석 EPS에 자체 민감도 배수 8·10·12배를 적용했다. 이 배수는 동종사 거래배수나 컨센서스가 아니다. 영업외 순손익을 0으로 놓았고, 주당이익에 이미 주주 지분을 반영하므로 순현금을 다시 더하지 않는다.",
              "시나리오별 연간 EPS(달러, 보수 / 기준 / 낙관)는 " + ", ".join(annual) + f"이다. 기준 물량·세율·배수에서 W당 세전 기여이익이 1센트 바뀌면 주당가치는 {val['eps_per_cent']*10:.2f}달러 변한다. 이 이익이 {(val['base']-v['close'])/(val['eps_per_cent']*10):.2f}센트/W만 낮아져도 기준가치와 종가의 차이가 사라진다."],
             ["2027년 조건부 추정","보수","기준","낙관"],
             [["매출(백만 달러)",*[f"{paths[k]['years'][1]['revenue']:,.1f}" for k in CASES]],["영업이익(백만 달러)",*[f"{paths[k]['years'][1]['operating_income']:,.1f}" for k in CASES]],
              ["희석 EPS(달러)",*[f"{paths[k]['years'][1]['eps']:.2f}" for k in CASES]],["적용 PER(배)",*items("pe",0)],
              ["조건부 주당가치(달러)",*[f"{val[k]:,.2f}" for k in CASES]],["기준일 종가 대비",*[f"{paths[k]['upside']*100:+.1f}%" for k in CASES]]]),
        page("q3 ir eia","다음 공시에서 투자 논리를 바꿀 조건",
             "출하 지연, 공제 적격성, 보조금채권 회수 중 어느 항목이 손익이나 현금에 먼저 나타나는지 확인한다.",
             [f"보조금채권의 기초잔액 회수율을 분기당 15·30·45%로 둔 보수·기준·낙관에서 향후 8분기 기말현금 최저값은 각각 {risk['bear']:,.0f}·{risk['base']:,.0f}·{risk['bull']:,.0f}백만 달러다. 세 경우 모두 확인된 금융자산을 새 자금으로 더하지 않았다.",
              stress_text + " 미인출 차입과 자사주 매입은 모두 미반영했다."],
             ["확인할 사건","관찰 기준","바꿀 추정"],
             [["4분기 모듈 인도","판매가 4.3GW 하회","다음 분기에 이연된 인도와 단가 재산정"],
              ["미국 생산 적격 판매","4분기 미국 생산 판매 3.4GW 하회","공제율과 영업이익 하향 검토"],
              ["공제 현금화","공제는 증가하나 미수금 회수 지연","이익을 유지해도 현금 경로 하향"],
              ["사우스캐롤라이나 2단계","2027년 중반 가동 일정 변경","미국 마감 비중·단위원가 수정"],
              ["보증·약정","배상 손실이나 추가 보증비용이 계량됨","주석의 실제 금액을 새 비용으로 반영"]]),
        page("q3 ir fy stock eia","숫자를 재현하는 원문과 남은 질문",
             "재무제표와 전망은 기준일을 고정했다. 원문으로 재계산되는 기말 현금·자본·분기 EPS를 먼저 대조했다.",
             ["발행사는 미국 보통주 FSLR(CIK 1274494), 결산월은 12월이다. 재무표의 금액은 백만 달러, EPS는 주당 달러다. GW는 10억 W로 환산했다. 분기 단독과 9개월 누적은 독립적으로 비교했다.",
              "미확인 항목은 고객별 납기·해지권 전수, 공장별 수율, 계약별 확정 판가와 회수일, 검증 가능한 기준일 컨센서스다. 이 때문에 이익·주당가치 범위는 가정이 충족될 때의 값으로 읽어야 한다."],
             ["검산·자료","재현 방법","결과"],[["9월 말 자산",f"{v['liabilities']:,.3f} + {v['equity']:,.3f}",f"{v['assets']:,.3f}백만 달러"],
             ["9개월 현금¹","2,814.031−402.714−428.067−393.980+3.670","1,592.940백만 달러²"],["3분기 EPS","571.063 ÷ 107.702","5.30달러"],
             ["수주 W당 평균","135억 달러 ÷ 440억 W","30.68센트/W"],["시세 기준","회사 IR, 11월 19일 정규장","151.95달러"],["¹ 현금흐름표 ² 제한현금 포함","재무상태표 일반 현금은 1,576.003","범위 차이 16.937백만 달러"]]),
    ]


def case_comparison(as_of, fixture=None, model=None):
    e = case_evidence(as_of, fixture=fixture)
    if not e:
        return {}
    m = model if model is not None else case_model(as_of, fixture=e)
    x = m["scenarios"]["base"]
    return _page({s["id"]:{**s,"locator":s["section"]} for s in e["sources"]},"q3 ir stock eia",
        "한화솔루션 원본과 FSLR 리포트 비교","투자 질문의 우선순위를 가리는 데 유의미하다. 공장별 실사와 공개 시장가격을 검증하는 깊이에는 차이가 있다.",
        ["서로 다른 회사를 같은 기준일에 검토했다. 원본 39쪽에서 판가·수량·현금·주당가치의 연결을 뽑고 FSLR 14쪽에서 대응 산식과 출처를 재계산했다. 아래 원본 수치는 첨부 PDF 표를 사용했다.",
         f"FSLR에서 새로 답한 질문은 미국 생산의 이익이 언제 현금이 되는가이다. 3분기 원가 차감 보조금 제거 후 영업손익은 −91.9백만 달러, 9개월 단순 FCF는 −837.4백만 달러다. 같은 단가에서도 수금 속도가 달라지면 자금 사정이 달라진다. 이 비교로 예측 정확도나 투자 수익률은 측정하지 않았다."],
        ["검토 항목·판정","한화솔루션 원본","FSLR 웹·PDF"],
        [["판가·수량 · 충족","16·31쪽. 3.30센트 × 5.3/8.6 = 모듈당 관세 2.03센트/W","4~5쪽. 135억/440억 = 30.68센트/W. 계약평균과 당기 연결매출/판매량을 구분"],
         ["공장별 검증 · 부분 충족","17쪽. 카터스빌 248/1,051 = 23.6%. 시간가동률 98.3%와 구분","3~4쪽. 전사 생산 4.3GW·판매 4.1GW 확인. 공장별 양품률은 미확인"],
         ["현금 이중계상 · 충족","26~27쪽. −159.10−6,487.70−5,705.22 = −12,352.02억 원. 미사용 증자금 분리","8~9쪽. −402.714−434.662 = −837.376백만 달러. 5억 달러 매입 승인액은 지급액에서 제외"],
         ["주당가치 · 충족","33~34쪽. EPS 5,059 × 10 = 50,590원, 100원 단위 50,600원","10~12쪽. FY27 기준 EPS " + f"{x['years'][1]['eps']:.2f} × 10, 미반올림 주당가치 {x['price']:.2f}달러. 1센트/W 민감도 병기"],
         ["외부 교차검증 · 부분 충족","35·39쪽. 기관별 전망·견적·날짜·단위 구분","12~14쪽. 회사 IR·SEC·EIA 대조. 기준일의 실거래 단가·집계 컨센서스 미확인"],
         ["반증 가능성 · 충족","35쪽. 적격 판매, 공제 제외 손익, 현금 회수 추적","13쪽. 4분기 모듈 판매 4.3GW 및 미국산 판매 3.4GW 하회 여부와 미수금 회수 추적"]])


def case_tables(as_of, fixture=None, model=None):
    """Full precision is in the specification. These web appendices show all three model paths."""
    e = case_evidence(as_of, fixture=fixture)
    if not e:
        return []
    m = model if model is not None else case_model(as_of, fixture=e)
    sources = {s["id"]:{**s,"locator":s["section"]} for s in e["sources"]}
    tables = []
    for name in CASES:
        p = m["scenarios"][name]
        periods = p["quarters"] + p["years"]
        tables.append(_page(sources,"q3 ir",LABELS[name]+" 시나리오 상세",
            "회사 가이던스를 기준점으로 둔 자체 추정 · 금액은 백만 달러, EPS는 달러",
            ["2026년 연간은 9개월 실적과 4분기 전망을 합산했다. 연도·분기 말 현금은 잔액이다. "
             "기타 자산·부채는 9월 말 잔액을 유지하고 운전자본은 순영업자산으로 표시했다."],
            ["기간","판매 GW","매출","영업이익","순이익","CFO","설비투자","기말현금","EPS"],
            [[r["period"],f"{r['volume']:.2f}",*[f"{r[key]:,.1f}" for key in
                ("revenue","operating_income","net_income","cfo","capex","ending_cash")],f"{r['eps']:.2f}"] for r in periods]))
    return tables
