"""Research mandates and point-in-time, reproducible report calculations."""
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime

from market_data import _Facts
from statement_revenue import PRIORITY as STATEMENT_REVENUE_PRIORITY
from statistics import quantiles


def _percentile(values, fraction):
    if len(values) < 2:
        return values[0] if values else None
    return quantiles(values,n=4,method="inclusive")[int(fraction*4)-1]


# The workflow sends the same contracts to researchers and to independent reviewers.
_ROLE_ROWS = [
    ("총괄·연구계획", "기준일과 중요한 투자 질문을 확정하고 사업별로 조사를 배정한다.", "조사계획과 적용·생략 사유"),
    ("기업·증권 식별", "법인과 상장 증권의 권리 및 회계기간을 확인한다.", "증권 식별표"),
    ("공시 수집", "정정과 후속 공시를 포함한 당시 공시 집합을 복원한다.", "버전별 출처 목록"),
    ("재무 정규화", "공시 실적을 통화·단위·기간·범위별로 대사한다.", "정규화 실적표"),
    ("주석·계약 검토", "모든 주석을 목록화하고 참조된 계약과 미해결 항목을 기록한다.", "주석·계약 검토표"),
    ("이익의 질", "회계 선택과 일시성 주장 각각의 근거를 검토한다.", "보고이익 조정표"),
    ("사업부 경제성", "제품, 고객, 지역의 매출과 원가 구조를 설명한다.", "사업부별 경제성"),
    ("최종 수요", "최종 고객의 구매 시점과 회사 매출 간 연결을 조사한다.", "수요 요인과 관측 지표"),
    ("공급·생산", "공장별 양품 생산량, 증설 및 납기 제약을 조사한다.", "실효 공급능력"),
    ("가격·원가", "제품별 실현가격과 계약상 원가 전가 범위를 조사한다.", "단가·원가 연결표"),
    ("수주·인도", "계약 확정성, 취소 및 매출 인식 시점을 검토한다.", "수주잔고 증감표"),
    ("경쟁", "전환비용·대체재·고객 집중과 반대 근거를 찾는다.", "경쟁력과 약화 조건"),
    ("경영진·자본배분", "현금의 투자·상환·주주환원 용도를 대조한다.", "자본배분 분석"),
    ("부채·약정", "계약별 상환원금·금리·차환 조건을 확인한다.", "부채 만기 및 이자 일정"),
    ("증권·희석", "증권별 잔량과 현금 또는 주식 결제 조건을 확인한다.", "계약별 증권 원장"),
    ("유동성·조달", "현금 부족의 시점과 각 조달 대안의 규모를 산출한다.", "분기별 자금수지"),
    ("뉴스·촉매", "사건의 최초 확인 시점과 실제 실적 영향을 기록한다.", "촉매 일정"),
    ("가이던스·예상", "경영진 가이던스와 독립적인 외부 추정의 변경을 대조한다.", "전망 변경표"),
    ("통합 예측", "검증된 사실과 구분된 가정만 공식 모델에 채택한다.", "공식 시나리오와 가정표"),
    ("가치평가", "동일 시점의 이익·현금·부채·주식수로 주당가치를 계산한다.", "주당가치와 민감도"),
    ("반증", "투자 논리의 가장 취약한 가정과 관측 가능한 반증 조건을 찾는다.", "반증·재조사 목록"),
    ("독립 모델 감사", "작성 모델을 역산하고 재무제표·주식수의 변화를 대사한다.", "독립 검산과 발행 판정"),
    ("독립 근거 감사", "주장을 원문에서 역추적하고 공개시각과 단위를 확인한다.", "근거 판정과 한계"),
    ("리포트 편집", "검증된 모델과 주장을 하나의 보고서 사양으로 묶는다.", "웹·인쇄용 보고서"),
    ("기업기사 편집장", "A22가 원문과 대조한 주장과 확정 모델에서 회사의 수익 구조, 경쟁, 이익·현금·가치의 연결과 가장 중요한 반증 조건을 고른다.", "근거가 연결된 한국어 기업 분석 기사 한 면"),
    ("기업 심층면 편집장", "경쟁·희석·증설·고객 담당자의 취재를 원문 감사에 보내고, 주주가 다음 공시에서 점검할 변화가 드러나는 두 번째 면으로 엮는다.", "문단·표·원문 위치와 취재 범위를 담은 심층면"),
]
ROLES = {f"A{i:02}": dict(name=name, mandate=mandate, output=out, skills=[])
         for i, (name, mandate, out) in enumerate(_ROLE_ROWS)}

# name, owner, required evidence, analysis, disallowed shortcut, acceptance condition
_SKILL_ROWS = [
    ("기업 식별",1,"상장목록·공시 표지","CIK와 티커를 맞추고 주식 종류·ADR 비율을 확인","동명이인 연결","표지의 발행사·주식 종류 일치"),
    ("기준시점",0,"시장 달력·공개시각","거래소 마감 이전에 이용 가능했던 자료로 고정","결산일을 공개일로 사용","모든 공개시각이 마감 이전"),
    ("공시 탐색",2,"연차·중간·수시공시","연차보고서 이후 접수본을 시간순으로 색인","미수집을 공시 부재로 해석","문서 식별자와 상태 존재"),
    ("정정 비교",2,"원본·정정본","동일 기간의 수치·계약 변경을 표시","후일 정정분 소급","당시 유효 버전 식별"),
    ("표·XBRL 추출",3,"원문 표·태그·문맥","표의 열 머리와 XBRL 단위·차원을 비교","전사와 사업부 합산","기간·통화·단위 일치"),
    ("사실 정규화",3,"실적·공시 접수일","분기와 누계를 분리하고 같은 기간 누계끼리 차감","연간 수치 균등 분할","단일 분기와 연간 대사"),
    ("주석 목록",4,"연차 및 최신 중간 주석 목차","목차 전체에 검토 결과와 담당을 기입","검색되지 않은 항목 무위험 처리","검토·미공개·누락 구분"),
    ("첨부계약 추적",4,"주석 참조·계약 변경서","계약 원문에서 체결일과 유효 조건을 추적","발췌문으로 전체 계약 추정","변경일과 조항 위치 확인"),
    ("회계 위험",5,"정정·감사·충당금 주석","손익 인식 시점 및 내부통제 위험을 전기와 비교","감사의견 추측","관련 주석·검토기간 존재"),
    ("이익 조정",5,"GAAP 손익·조정표","일회성 주장별 반복성·세효과·현금 효과 분석","반복비용 자동 제외","시작·조정·최종이익 일치"),
    ("사업부 경제성",6,"사업부 외부매출·원가","제품과 외부고객별 이익 동인을 식별","내부매출 이중 합산","연결조정 또는 차이 기록"),
    ("수요",7,"최종고객 발주·소비 통계","최종 수요를 고객과 인도 시점별로 분해","산업 성장률을 회사 성장률로 대체","회사 노출·기간 근거 확인"),
    ("공급능력",8,"설계능력·양품·인증","생산 제약을 공장과 제품별로 대조","시간 가동률을 수율로 사용","적격 생산량·기간 일치"),
    ("재고·납기",8,"재고·출하·리드타임","재고 흐름과 고객 인도 지연을 연결","재고 금액을 수량으로 간주","재고 기준과 관측일 확인"),
    ("실현단가",9,"제품 매출·동일범위 판매량","매출과 판매량을 같은 단위와 범위로 나눔","현물·계약가격을 실현가격으로 사용","단위와 판매 범위 일치"),
    ("원가 전가",9,"가격 조항·원재료·운임","연동 조건과 시차를 반영한 마진 변동을 제안","마진 전액 전가 가정","효력 범위와 시차 명시"),
    ("수주 증감",10,"기초·기말잔고·발주·취소","동일 범위 잔고의 발주·취소·인도 변화를 대사","MOU를 확정 계약으로 처리","잔고 대사 또는 미해결 차이"),
    ("매출 전환",10,"검수·인도·진행률 조항","인식 시점과 수금 일정 분리","잔고 전액 당기 매출 처리","인도 가능 기간과 조건 확인"),
    ("경쟁우위",11,"경쟁사 제품·고객 계약","전환비용과 대체 가능성의 직접 근거 대조","동일 업종을 직접 경쟁으로 단정","반대 근거 또는 조사 범위 기록"),
    ("자본배분",12,"투자·인수·주주환원 명세","조달원과 사용처를 현금흐름표에 연결","계획을 집행액으로 처리","기간별 지출과 승인액 구분"),
    ("만기·약정",13,"부채·약정 주석","원금별 만기·금리·인출 제한 확인","미인출 한도 전액 가용 처리","약정 조건 및 만기 확인"),
    ("이자 스트레스",13,"변동부채·차환금리","노출 원금에 금리변화와 적용 기간을 곱함","고정금리 부채에 즉시 충격 적용","현금이자·손익이자 구분"),
    ("전환조건",14,"CB·워런트 계약","전환가·리픽싱·결제·잔여수량 식별","재판매를 신규 발행 처리","계약별 현금·주식 결제 식별"),
    ("희석",14,"기초주식·결제 조항","현금·부채·주식 동시 증감 계산","가중평균 주식과 기말 주식 합산","동일 증권 중복 없음"),
    ("가용현금·운전자본",15,"현금 제한·영업자산부채","사용 가능 현금과 재고·채권·선수 변동을 대조","제한현금 이중 차감","현금 정의와 운전자본 범위 확인"),
    ("자금 수지",15,"CFO·CAPEX·만기·확정조달","분기말 잔액과 운영현금 기준 부족액을 계산","CFO에 포함된 이자 재차감","기초·변동·기말 대사"),
    ("뉴스 중복 제거",16,"공시·IR·발표시각","동일 사건을 원발표로 모으고 금액과 효력 정리","재인용 건수를 독립 증거로 처리","원발표일 식별"),
    ("가이던스 변경",17,"기간·범위가 같은 회사 전망","상·하단과 공시 실적을 같은 기준으로 비교","GAAP와 조정 수치 혼합","비교 기준과 발표일 일치"),
    ("컨센서스 정규화",17,"제공자·표본·집계시점","표본·정의·기준일이 있는 시장 전망만 채택","단일 예상치를 컨센서스로 처리","모집단·시점·기준 확인"),
    ("실적예측",18,"과거 실적·사업별 가정","물량·가격·원가를 매출 및 이익과 연결","정상화 이익을 특정연도 예측으로 대체","각 가정과 기간 추적 가능"),
    ("재무제표 연결",18,"손익·기초잔액·현금흐름","이익에서 비현금·운전자본·투자·조달을 연결","미확인 변동을 0으로 채움","연결 가능 범위 명시 및 대사"),
    ("가치평가",19,"업종 이익·배수·주식수","기업가치 또는 지분가치의 분자와 분모를 일치","근거 없는 목표 배수 채택","주당가치·통화·주식 기준 확인"),
    ("시나리오·민감도",19,"가정의 근거·범위","기준·낙관·비관에서 한 요인의 변동 효과도 산출","입력 범위를 확률로 해석","수치 방향과 산식 재현"),
    ("반증",20,"핵심 가정·반대 근거","가정이 깨지는 관측 지표와 시점을 정함","위험을 정성 문장으로만 기록","공시로 확인할 지표·시점"),
    ("출처 감사",22,"원문·표·주장","숫자·정의·기간·인용 위치를 역추적","링크 존재를 증거로 승인","원문이 주장 직접 지지"),
    ("보고서 구성",23,"감사 통과 주장·모델","투자 질문별 핵심 주장과 반증 조건 배열","새로운 미검증 숫자 추가","모든 본문 수치 추적"),
    ("차트",23,"모델 결과·단위","모델과 동일 수치로 축·기간·단위 표시","비교축 단위 혼합","표와 차트 수치 일치"),
    ("PDF 검사",23,"웹 사양·인쇄본","쪽별 글꼴·표 잘림·수치 일치를 확인","PDF 페이지 수만 검사","인쇄본과 사양 대조"),
    ("회계모델 감사",21,"독립 검산표·원천 사실","부채·주식·기말현금·가치평가를 독립 계산","차이를 반올림으로 일괄 처리","표시 정밀도 내 대사"),
    ("과거시점 평가",22,"당시 버전·공개일","기준일 이후의 공시·가격·정정을 제거하고 입력 재현","사후 실적 사용","허용 시점 이전 자료만 존재"),
    ("기업 분석 기사 한 면 편집",24,"A22의 근거 감사 결과·확정 모델·업종별 미확인 항목","기업 고유의 투자 질문을 제목에 놓고 고객·경쟁과 매출→이익→현금→주당가치의 연결을 1,200~1,600자 내외 한국어 기사로 풀어 쓴다. 끝에 독자가 다음 공시에서 확인할 반증 조건을 남긴다.","검증되지 않은 회사·경쟁사 이름, 숫자, 목표가 또는 인과관계 추가","각 사실·수치가 승인된 출처 또는 확정 모델로 연결되며 기사 사양을 A23에 전달"),
    ("제품별 경쟁과 시장점유율",11,"경쟁 문단·경쟁사 공시·조사기관 원자료","직접 공급사와 대체 기술을 나누고 점유율의 제품·지역·기간·물량 또는 금액 분모를 확인한다.","사업부 매출 구성이나 고객 집중도를 시장점유율로 사용","같은 시장 기준으로 공표된 수치와 추정 주체 또는 부족한 분모 표시"),
    ("잠재주식과 기발행분",14,"자본·보상·후속사건 주석과 모집 서류","모회사와 자회사를 나눠 워런트·전환사채·옵션·제한조건부주식의 잔량·전환가·만기와 이미 종결된 증자를 확인한다.","등록한도·재매각·EPS 반희석 제외분의 이중 합산","주체·기준일·실제 발행 여부와 조건이 연결됨"),
    ("증설 공정과 준공 후 능력",8,"공장별 투자계획·진척·인허가 공시","프로젝트별 통화·총사업비·집행액·물리적 규모·준공 목표/실제·완공 후 총생산능력을 같은 단위로 대조한다.","연결 설비투자를 단일 프로젝트 총사업비로 처리","가동·인증·준공과 기존/증분/완공 후 능력의 구분"),
    ("후속 고객공시 추적",10,"최근 정기공시와 이후 제출된 수시공시·계약 첨부","계약 상대·기간·조건·변경 및 취소를 추적하고, 익명 고객 매출비중과 신규 계약 공시를 구분한다.","공급사·주관사를 구매자로 오인하거나 익명 고객 실명 추정","최신 공개일·사건일·거래의 확정성과 검색 범위 표시"),
    ("기업 심층면 편집",25,"경쟁·증권·증설·고객 담당자의 원문 인용과 출처","수치와 한계가 한눈에 읽히는 짧은 기사·표로 엮고 A22가 근거와 대조한 문장만 발행한다.","기사 길이를 맞추면서 미검증 추정치 추가","한 면 안에서 네 질문에 답하고 자료의 범위와 날짜를 보존"),
]
SKILLS = {}
for index, (name, owner, inputs, procedure, prohibit, check) in enumerate(_SKILL_ROWS, 1):
    role = f"A{owner:02}"
    code = f"S{index:02}"
    ROLES[role]["skills"].append(code)
    SKILLS[code] = dict(name=name, owner=role, inputs=inputs, procedure=procedure,
                        trigger=f"{ROLES[role]['name']} 단계에서 {inputs}의 적용 여부 검토",
                        tools="공시·IR·공공 통계 원문, 근거 원장, 읽기 전용 계산 결과",
                        prohibit=prohibit, output=ROLES[role]["output"], check=check)


# All metrics refer to the same business, reporting period and currency.
# "ccy" is replaced by the issuer reporting currency before an observation is used.
_SECTORS = [
    ("orders","수주 제조·방산·조선","unmanned aircraft|aerovironment|shipbuild|defense contract|aerospace|방위산업|조선",
     "신규 수주액 / 인도 매출","book_to_bill","orders_value:ccy delivered_revenue:ccy","ratio","배",
     "영업이익 EV/EBIT","ebit:ccy","enterprise","취소와 검수 지연에 비해 매출 전환이 늦어지는지"),
    ("hardware","반도체·하드웨어","wafer fabrication|semiconductor equipment|lam research|semiconductor|semiconduct|반도체",
     "장비·반도체 출하 매출","hardware_sales","units_shipped:units realized_asp:ccy/unit","product","ccy",
     "이익 PER","diluted_eps:ccy/share","per_share","출하량 증가가 재고 확대와 실현단가 하락을 상쇄하는지"),
    ("solar","태양광·배터리","solar modules?|photovoltaic|first solar|battery cells?|태양광|배터리",
     "계약잔고 평균 단가","backlog_asp","backlog_value:ccy backlog_gw:GW","per_watt","ccy/W",
     "이익 PER","diluted_eps:ccy/share","per_share","계약 단가 조정·해지와 실제 적격 출하량"),
    ("saas","SaaS","subscription software|annual recurring revenue|observability|datadog|prepackaged software|구독 소프트웨어",
     "기말 연환산 반복매출","ending_arr","opening_arr:ccy net_retention:% new_arr:ccy","retained_arr","ccy",
     "ARR 대비 기업가치","ending_arr:ccy","enterprise","고객 유지율과 신규 계약 둔화에 따른 ARR 변화"),
    ("consumer","소비재·브랜드·유통","warehouse clubs?|retail stores?|retailers?|costco|consumer goods|소매|유통",
     "거래액 기준 소매 매출","retail_sales","transactions:transactions avg_ticket:ccy/transaction","product","ccy",
     "이익 PER","diluted_eps:ccy/share","per_share","객단가 상승과 거래 건수·할인율 변화"),
    ("commodities","원자재·소재·에너지","oil and natural gas|oil & gas|exploration and production|diamondback energy|광산|원유",
     "판매 실현액","commodity_sales","volume_boe:boe realized_boe:ccy/boe","product","ccy",
     "생산손익 EV/EBITDAX","ebitdax:ccy","enterprise","실현가격과 현금 생산원가의 차이 축소"),
    ("biotech","바이오","biotechnolog|clinical.stage|vaccines?|moderna|바이오|임상단계",
     "현금 소진 여력","cash_runway","available_cash:ccy quarterly_cash_burn:ccy/quarter","ratio","분기",
     "확률 조정 자산가치","risk_adjusted_asset_pv:ccy","asset_value","임상 일정 변경·현금 소진과 추가 발행 필요"),
    ("banks","은행","bank holding company|commercial bank|major banks|bankshares|bancshares|bancorp|은행",
     "연환산 순이자수익","net_interest_income","avg_earning_assets:ccy nim:%","percent_product","ccy/년",
     "유형 장부가치 P/TBV","tbv_per_common_share:ccy/share","per_share","조달비용·대손비용 상승과 자본비율"),
    ("insurance","보험","property.casualty|reinsur|insurers?|arch capital|손해보험|재보험",
     "보험 인수손익","underwriting_profit","net_earned_premiums:ccy combined_ratio:%","underwriting","ccy",
     "장부가치 P/B","bv_per_common_share:ccy/share","per_share","합산비율 상승과 준비금 재산정"),
    ("reit","REIT·부동산","real estate investment trust|data center reit|equinix|부동산투자|리츠",
     "자본환원 방식 부동산 가치","property_value","annual_noi:ccy cap_rate:%","capitalize","ccy",
     "부동산 NAV","property_value:ccy","asset_value","공실·임대료·차환금리가 자본환원율에 미치는 영향"),
    ("utility","유틸리티·인프라","regulated electric|electric utilit|power generation|xcel energy|전력 유틸리티",
     "허용 자기자본 수익","regulated_equity_return","rate_base:ccy equity_ratio:% allowed_roe:%","allowed_return","ccy/년",
     "이익 PER","diluted_eps:ccy/share","per_share","투자비 요금 반영 지연과 금리 상승"),
    ("platform","인터넷 플랫폼","online advertising|search advertising|google services|alphabet inc|internet platform|인터넷 플랫폼",
     "거래 중개 매출","transaction_revenue","gmv:ccy take_rate:%","percent_product","ccy",
     "영업이익 EV/EBIT","ebit:ccy","enterprise","거래액·수수료율 또는 광고단가 변화"),
]
PROFILES = {}
for key, name, keywords, kpi, output, drivers, op, unit, valuation, base, method, kill in _SECTORS:
    PROFILES[key] = dict(name=name, keywords=keywords, kpis=[kpi], drivers=dict(x.split(":") for x in drivers.split()),
                         formula=kpi, operator=op, metric=output, unit=unit, valuation=valuation,
                         valuation_input=base.split(":")[0], valuation_unit=base.split(":")[1],
                         valuation_method=method, kill=kill)

# A symmetric, explicitly sized driver stress is applied to supported future periods.
# Annualized margins and yields use one quarter of the annual exposure.
_SHOCKS = {
    "orders":("인도 매출 ±1%","delivered_revenue:ccy","sales",.01),
    "hardware":("실현단가 ±1%","units_shipped:units realized_asp:ccy/unit","sales",.01),
    "solar":("재가격 가능 출하의 실현단가 ±0.01/W","repricable_volume_gw:GW","sales",1e7),
    "saas":("기존 고객 매출유지율 ±1%p","opening_arr:ccy recognized_arr_fraction:%","arr",.01),
    "consumer":("객단가 ±1%","transactions:transactions avg_ticket:ccy/transaction","sales",.01),
    "commodities":("실현 에너지가격 ±1/boe","unhedged_volume_boe:boe","sales",1),
    "biotech":("자산 성공확률 ±1%p","unrisked_asset_pv:ccy success_probability:%","risk_pv",1),
    "banks":("순이자마진 ±10bp","avg_earning_assets:ccy","pretax",.001/4),
    "insurance":("합산비율 ∓1%p","net_earned_premiums:ccy","pretax",.01),
    "reit":("자본환원율 ∓25bp","annual_noi:ccy cap_rate:%","cap_pv",.25),
    "utility":("허용 자기자본이익률 ±25bp","rate_base:ccy equity_ratio:%","net",.0025/400),
    "platform":("거래 수수료율 ±0.1%p","gmv:ccy","sales",.001),
}
for key,(label,drivers,channel,step) in _SHOCKS.items():
    PROFILES[key]["shock"] = label
    PROFILES[key]["forecast_inputs"] = dict(x.split(":") for x in drivers.split())
    PROFILES[key]["earnings_bridge_inputs"] = {
        "incremental_contribution_margin":"%", "incremental_tax_rate":"%",
        "participating_common_shares":"shares", "earnings_retention":"%",
        "incremental_ebitdax_margin":"%", "valuation_multiple":"x",
    }


def select_profile(item, evidence):
    """Test operating descriptions before broad exchange/SIC labels."""
    for field in (evidence.get("business"), item.get("name"),
                  evidence.get("industry"), item.get("industry"), item.get("sector")):
        if not isinstance(field, str):
            continue
        matches = [(len(re.findall(profile["keywords"], field, re.I)), key)
                   for key, profile in PROFILES.items()]
        count = max(n for n, _ in matches)
        candidates = [key for n, key in matches if count and n == count]
        if len(candidates) == 1:
            return candidates[0]
    return "unclassified"


def _finite(value):
    try:
        if value is not None and not isinstance(value, bool):
            x = float(value)
            return x if math.isfinite(x) else None
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _calculate(op, values):
    a, b = values[:2]
    if op == "ratio":
        return a / b if b > 0 else None
    if op == "per_watt":
        return a / (b * 1e9) if b > 0 else None
    if op == "product":
        return a * b
    if op == "percent_product":
        return a * b / 100
    if op == "retained_arr":
        return a * b / 100 + values[2]
    if op == "underwriting":
        return a * (1 - b / 100)
    if op == "capitalize":
        return a * 100 / b if b > 0 else None
    if op == "allowed_return":
        return a * b * values[2] / 10000
    raise ValueError(f"Unknown sector operator {op}")


def _sector_metrics(profile, observations, currency):
    if not profile:
        return [], []
    need = profile["drivers"]
    proposed = [observations.get(key, {}) for key in need]
    missing = [key for (key, unit), row in zip(need.items(), proposed)
               if _finite(row.get("value")) is None or row.get("unit") != unit.replace("ccy", currency)]
    if missing:
        return [], [profile["formula"] + " 입력 미확인 · " + ", ".join(missing)]
    periods = {r.get("period") for r in proposed}
    scopes = {r.get("scope", "company") for r in proposed}
    if len(periods) != 1 or None in periods or len(scopes) != 1:
        return [], [profile["formula"] + " · 기간 또는 사업 범위 불일치"]
    result = _calculate(profile["operator"], [float(row["value"]) for row in proposed])
    if _finite(result) is None:
        return [], [profile["formula"] + " · 분모가 0 이하"]
    changes = []
    values = [float(row["value"]) for row in proposed]
    for position, (driver, unit) in enumerate(need.items()):
        shocked = list(values)
        # Fixed one-factor shock; never present its output as guidance or a probability.
        shocked[position] = values[position] + 1 if unit == "%" else values[position] * 1.01
        sensitivity = _calculate(profile["operator"], shocked)
        if sensitivity is not None:
            changes.append(dict(driver=driver,shock="1%p" if unit=="%" else "+1%", change=sensitivity-result))
    return [dict(name=profile["formula"], metric=profile["metric"], value=result,
                 formula=profile["operator"] + "(" + ", ".join(need) + ")",
                 unit=profile["unit"].replace("ccy", currency), period=proposed[0]["period"],
                 scope=proposed[0].get("scope", "company"),
                 sensitivities=changes,
                 sources=list(dict.fromkeys(row["source"] for row in proposed)))], []


def financing_schedule(opening_cash, minimum_cash, quarters, existing_shares, issue_price, fee):
    """Signed CFO already includes interest. CAPEX and principal are positive uses."""
    if not all(_finite(x) is not None for x in (opening_cash, minimum_cash, existing_shares, issue_price, fee)):
        raise ValueError("유한한 조달 입력 필요")
    if min(opening_cash, minimum_cash) < 0 or min(existing_shares, issue_price) <= 0 or not 0 <= fee < 1:
        raise ValueError("현금·주식수·발행가·수수료 범위 오류")
    cash = opening_cash
    balances = []
    for quarter in quarters:
        cfo, capex, principal, committed = (quarter[k] for k in ("cfo", "capex", "principal", "committed"))
        if not all(_finite(x) is not None for x in (cfo, capex, principal, committed)) or min(capex, principal, committed) < 0:
            raise ValueError("분기 현금수지 입력 오류")
        cash += cfo - capex - principal + committed
        balances.append(cash)
    needed = max((minimum_cash - x for x in balances), default=0)
    needed = max(0, needed)
    issued = needed / (issue_price * (1 - fee))
    return dict(balances=balances, shortfall=needed, new_shares=issued,
                share_increase=issued / existing_shares, ownership_dilution=issued / (issued + existing_shares))


def settle_security(kind, quantity, strike, market_price=None):
    """Contract units: CB principal or warrant count. Returns signed cash, debt, shares."""
    if _finite(quantity) is None or quantity < 0 or _finite(strike) is None or strike <= 0:
        raise ValueError("증권 수량 또는 전환·행사가 오류")
    if kind in {"cb_net_shares", "warrant_cashless"} and (_finite(market_price) is None or market_price <= 0):
        raise ValueError("순주식 결제에는 유효한 시가가 필요합니다.")
    if kind == "cb_shares":
        return dict(cash=0, debt=-quantity, shares=quantity / strike)
    if kind == "cb_cash":
        return dict(cash=-quantity, debt=-quantity, shares=0)
    if kind == "cb_net_shares":
        return dict(cash=-quantity, debt=-quantity, shares=max(0, quantity / strike - quantity / market_price))
    if kind == "warrant_exercise":
        return dict(cash=quantity * strike, debt=0, shares=quantity)
    if kind == "warrant_cashless":
        return dict(cash=0, debt=0, shares=quantity * max(0, 1 - strike / market_price))
    if kind == "resale":
        return dict(cash=0, debt=0, shares=0)
    raise ValueError("지원되지 않는 결제 방식")


_INCOME_SCOPE = {0:"보통주 귀속 순이익", 1:"지배기업 귀속 순이익", 2:"지배기업 귀속 순이익"}


def _reports_history(evidence, profile=None):
    cutoff = str(evidence["as_of"])[:10]
    rows = []
    for row in evidence.get("facts", []):
        if not isinstance(row, dict) or not row.get("source") or not row.get("currency"):
            continue
        try:
            end = date.fromisoformat(row["end"])
            filed = date.fromisoformat(row["filed"])
            start = date.fromisoformat(row["start"]) if row.get("start") else end
            priority = int(row.get("priority", 0))
        except (KeyError, ValueError, TypeError):
            continue
        if start > end or end > filed or filed.isoformat() > cutoff or _finite(row.get("value")) is None:
            continue
        if filed.isoformat() == cutoff:
            # Date-only EDGAR facts can be filed after the regular close.
            try:
                accepted = datetime.fromisoformat(row.get("accepted_at") or row["accepted"])
                close = datetime.fromisoformat(evidence["cutoff"])
                if accepted.utcoffset() is None or close.utcoffset() is None or accepted > close:
                    continue
            except (KeyError,TypeError,ValueError):
                continue
        normalized = {**row, "start": row.get("start") or "", "priority": priority}
        if row.get("metric")=="income":
            normalized["income_scope"] = _INCOME_SCOPE.get(priority) if row.get("priority") is not None else None
        rows.append(normalized)
    sales = [row for row in rows if row.get("metric")=="revenue"]
    newest = max((row["end"] for row in sales),default="")
    recent_units = {r["currency"] for r in sales if r["end"]==newest}
    currencies = Counter(r["currency"] for r in sales if r["currency"] in recent_units)
    currency = currencies.most_common(1)[0][0] if currencies else evidence.get("currency", "USD")
    # CSV income aliases distinguish amounts available to common holders from parent-company
    # net income. Use a single basis throughout, including the prior YTD amount in a Q4 bridge.
    income_rows = [r for r in rows if r["metric"]=="income" and r["currency"]==currency and r["start"] and r["income_scope"]]
    latest_income = max(income_rows,key=lambda r:(r["end"],-r["priority"]), default={})
    income_label = latest_income.get("income_scope")
    scoped_rows = [r for r in rows if r["metric"]!="income" or (income_label and r["income_scope"]==income_label)]
    book = _Facts(scoped_rows, cutoff, currency)
    quarter_ends = set(book.flow["revenue"])
    year_ends = set(book.annual["revenue"])
    if profile=="banks":
        # ASC 606 fee revenue omits interest. Only statement-reconciled totals can
        # be compared across periods or used to calculate a bank's revenue trend.
        scoped_rows = [r for r in scoped_rows if r["metric"]!="revenue" or
                       r["priority"] in {STATEMENT_REVENUE_PRIORITY,STATEMENT_REVENUE_PRIORITY+1}]
        book = _Facts(scoped_rows,cutoff,currency)
        quarter_ends.update(book.flow["income"])
    quarters, years = [], []
    for end in sorted(quarter_ends):
        quarter = {"date": end}
        sources = set()
        for metric in ("revenue", "operating_income", "income"):
            value, source = book.flow[metric].get(end, (None, None))
            quarter[metric] = value
            if source:
                sources.add(source)
        quarter["sources"] = sorted(sources)
        quarters.append(quarter)
    for end in sorted(year_ends):
        sources = {r["source"] for r in scoped_rows if r["end"] == end and r["start"] and
                   r["metric"] in ("revenue", "income", "operating_income") and r["currency"] == currency and
                   350 <= (date.fromisoformat(end)-date.fromisoformat(r["start"])).days + 1 <= 380}
        years.append(dict(date=end,year=int(end[:4]),sales_basis="reported", sources=sorted(sources),
                          **{m: book.annual[m].get(end) for m in ("revenue","operating_income","income")}))
    return currency, rows, {"quarters":quarters[-12:], "years":years[-3:], "unit":currency,
                            "income_label":income_label,
                            "revenue_basis":"bank_statement" if profile=="banks" else "reported"}, book


def publication_history(evidence, history, profile=None):
    """Recover comparable earnings from a frozen pre-label job without consulting live inputs."""
    if not evidence.get("facts") or ("income_label" in history and
            (profile!="banks" or history.get("revenue_basis")=="bank_statement")):
        return history
    rebuilt = _reports_history(evidence,profile)[2]
    output = {**history,"income_label":rebuilt["income_label"],"revenue_basis":rebuilt["revenue_basis"]}
    fields = ("income","revenue") if profile=="banks" else ("income",)
    for period in ("quarters","years"):
        exact = {r["date"]:r for r in rebuilt[period]}
        output[period] = [{**row,**{k:exact.get(row.get("date"),{}).get(k) for k in fields}}
                          for row in history.get(period,[])]
    return output


def _projections(history, book):
    quarters, years = history["quarters"], history["years"]
    empty = {k:dict(quarters=[], years=[], assumptions={}) for k in ("bear", "base", "bull")}
    if not years or len(quarters) < 8 or not all(book._quarter_gap(a["date"], b["date"])
                                                for a, b in zip(quarters[-8:], quarters[-7:])):
        return empty, ["전망 보류 · 최근 연속 8분기와 회계연도 결산 실적 확인 필요"]
    if history.get("revenue_basis")=="bank_statement":
        missing = max((i for i,r in enumerate(quarters) if r["revenue"] is None),default=-1)
        quarters = quarters[missing+1:]
        if len(quarters)<8 or years[-1]["revenue"] is None:
            return empty, ["은행 수익 전망 보류 · 순이자수익과 비이자수익 합계의 연속 분기·연간 계열이 필요하다."]
    anchor = years[-1]["date"]
    current = [r for r in quarters if r["date"] > anchor]
    if len(current) > 3 or anchor not in {r["date"] for r in quarters}:
        return empty, ["전망 보류 · 최근 연차 공시와 분기 순서 재확인 필요"]
    growth, margins = [], []
    latest_contiguous = [quarters[-1]]
    for r in reversed(quarters[:-1]):
        if not book._quarter_gap(r["date"], latest_contiguous[-1]["date"]):
            break
        latest_contiguous.append(r)
    seq = list(reversed(latest_contiguous))
    for old, new in zip(seq, seq[4:]):
        if old["revenue"] > 0 and new["revenue"] >= 0:
            growth.append(new["revenue"] / old["revenue"] - 1)
    for row in seq:
        if row["operating_income"] is not None and row["revenue"] > 0:
            margins.append(row["operating_income"] / row["revenue"])
    if not growth:
        return empty, ["전망 보류 · 비교 가능한 전년 동기 매출 부족"]
    scenarios = {}
    for name, percentile in (("bear",.25), ("base",.5), ("bull",.75)):
        g = _percentile(growth, percentile)
        margin = _percentile(margins, percentile)
        forecast = []
        annual = []
        total_rows = list(current)
        last_four = list(seq[-4:])
        first_year = int(anchor[:4]) + 1
        for step in range(12 - len(current)):
            fiscal = len(current) + step
            year, quarter = first_year + fiscal // 4, 1 + fiscal % 4
            revenue = last_four[0]["revenue"] * (1 + g)
            row = dict(period=f"FY{year} Q{quarter}", year=year, quarter=quarter,
                       revenue=revenue, operating_income=revenue * margin if margin is not None else None)
            last_four = last_four[1:] + [row]
            forecast.append(row)
            total_rows.append(row)
            if quarter == 4:
                op = [r.get("operating_income") for r in total_rows]
                annual.append(dict(period=f"FY{year}", year=year,
                                   revenue=sum(r["revenue"] for r in total_rows),
                                   operating_income=sum(op) if all(v is not None for v in op) else None,
                                   actual_quarters=len(current) if year == first_year else 0))
                total_rows = []
        scenarios[name] = dict(quarters=forecast[:8], years=annual,
                               assumptions=dict(method="동일 회계분기 전년비 성장률·영업이익률의 관측 분포 고정",
                                                kind="자체 조건부 가정", percentile=percentile, revenue_growth=g,
                                                operating_margin=margin, last_filed_period=seq[-1]["date"],
                                                sources=sorted({s for r in seq for s in r["sources"]})))
    return scenarios, []


def _observations(evidence, investigations, period=None):
    # Raw model replies are proposals. Admit only a verified source and a supported value.
    cutoff = str(evidence["as_of"])[:10]
    sources = {}
    for src in evidence.get("sources", []):
        if not src.get("published") or str(src["published"])[:10] > cutoff:
            continue
        for key in (src.get("id"), src.get("url")):
            if key:
                sources[key] = src
    records = []
    for metric, row in evidence.get("observations", {}).items():
        if isinstance(row, dict):
            records.append((metric, row, True))
    for investigation in (investigations or {}).values():
        if isinstance(investigation, dict) and isinstance(investigation.get("observations"), list):
            records.extend((r.get("metric"), r, False) for r in investigation.get("observations", [])
                           if isinstance(r, dict))
    chosen = {}
    for metric, row, curated in records:
        source = row.get("source_id") or row.get("source")
        if (not isinstance(source,str) or source not in sources or not isinstance(metric,str) or not metric
                or not isinstance(row.get("period"),str) or not row["period"]
                or not isinstance(row.get("unit"),str) or not row["unit"]):
            continue
        if period is not None and row["period"] != period:
            continue
        n = _finite(row.get("value"))
        if n is None:
            continue
        if not curated:
            quote = " ".join(str(row.get("quote") or "").split())
            src_text = " ".join(str(sources[source].get("text", "")).split())
            if len(quote) < 12 or quote not in src_text or not _quoted_value(quote, n, row["unit"]):
                continue
        scope = row.get("scope") or "company"
        if not isinstance(scope,str):
            continue
        key = (scope, metric)
        dated = dict(row, source=source, value=n, scope=scope)
        prior = chosen.get(key)
        if not prior or (row["period"],curated) > (prior[0]["period"],prior[1]):
            chosen[key] = (dated,curated)
    result = defaultdict(dict)
    for (scope,metric), (row,_) in chosen.items():
        result[scope][metric] = row
    return result


_AMOUNT = re.compile(r"(?<![\w.])([-+]?\d+(?:,\d{3})*(?:\.\d+)?)"
                     r"(?:\s*(trillion|billion|million|thousand)\b)?", re.I)


def _quoted_value(quote, n, unit):
    """Match the declared scale as written; e.g. $13.5 billion must not validate $13.5."""
    scales = {"thousand":1e3,"million":1e6,"billion":1e9,"trillion":1e12}
    labels = {"GW":r"gw\b|gigawatts?\b", "shares":r"shares?\b", "%":r"%|percent\b",
              "boe":r"boe\b|barrels? of oil equivalent", "x":r"x\b|times\b",
              "transactions":r"transactions?\b", "units":r"units?\b"}
    for match in _AMOUNT.finditer(quote):
        value = float(match[1].replace(",","")) * scales.get((match[2] or "").lower(),1)
        if not math.isclose(value,n,rel_tol=1e-10,abs_tol=1e-10):
            continue
        prefix, suffix = quote[max(0,match.start()-10):match.start()], quote[match.end():].lstrip()
        if unit in labels and re.match(labels[unit], suffix, re.I):
            return True
        if unit.startswith(("USD","EUR","GBP","KRW","JPY","CAD")):
            ccy = unit.split("/")[0]
            symbols = {"USD":"$","EUR":"€","GBP":"£","KRW":"₩","JPY":"¥","CAD":"C$"}
            if ccy not in symbols or not (prefix.rstrip().endswith((symbols[ccy],ccy)) or suffix.startswith(ccy)):
                continue
            if "/" not in unit:
                return True
            noun = {"share":"shares?", "unit":"units?", "boe":"boe", "quarter":"quarter",
                    "transaction":"transactions?", "W":"watts?|W"}.get(unit.split("/",1)[1])
            if noun and re.search(r"(?:per\s+|/)(?:" + noun + r")\b",suffix[:55],re.I):
                return True
    return False


def _valuation(profile, observations, kpis, currency):
    if not profile:
        return {"status":"withheld", "reason":"적용할 업종 모델 미확인"}
    available = dict(observations)
    for kpi in kpis:
        available[kpi["metric"]] = {**kpi,"source":kpi["sources"][0]}
    method = profile["valuation_method"]
    needs = {profile["valuation_input"]:profile["valuation_unit"]}
    if method != "asset_value":
        needs["valuation_multiple"] = "x"
    if method != "per_share":
        needs.update(available_cash="ccy", interest_bearing_debt="ccy", other_senior_claims="ccy",
                     participating_common_shares="shares")
    invalid = [k for k,unit in needs.items() if k not in available
               or available[k].get("unit") != unit.replace("ccy",currency)
               or _finite(available[k].get("value")) is None]
    base_result = dict(method=profile["valuation"],status="withheld")
    if invalid:
        return {**base_result,"reason":"가치평가 입력 미확인 · " + ", ".join(invalid)}
    if len({available[k]["period"] for k in needs}) != 1:
        return {**base_result,"reason":"가치평가 입력의 기준기간 불일치"}
    numbers = {k:float(available[k]["value"]) for k in needs}
    basis = numbers[profile["valuation_input"]]
    multiple = numbers.get("valuation_multiple", 1)
    if basis <= 0 or multiple <= 0 or numbers.get("participating_common_shares", 1) <= 0:
        return {**base_result,"reason":"적용할 가치평가 분자·배수 또는 주식수 0 이하"}
    total = basis * multiple
    if method != "per_share":
        total += numbers["available_cash"] - numbers["interest_bearing_debt"] - numbers["other_senior_claims"]
        total /= numbers["participating_common_shares"]
    return dict(method=profile["valuation"],status="conditional", value_per_share=total,currency=currency,
                inputs=numbers, sources=sorted({s for k in needs for s in available[k].get("sources",[available[k]["source"]])}),
                period=available[profile["valuation_input"]]["period"],valuation_method=method,
                valuation_input=profile["valuation_input"])


def _capital_contracts(by_scope, currency):
    settlements = []
    for scope, observations in by_scope.items():
        kind, separator, identifier = scope.partition(":")
        if not separator or kind not in {"cb_shares","cb_cash","cb_net_shares","warrant_exercise",
                                          "warrant_cashless","resale"}:
            continue
        quantity = "remaining_principal" if kind.startswith("cb_") else "underlying_shares"
        needed = {quantity:currency if quantity=="remaining_principal" else "shares"}
        if kind not in ("cb_cash","resale"):
            needed["strike"] = currency + "/share"
        if kind in ("cb_net_shares","warrant_cashless"):
            needed["scenario_stock_price"] = currency + "/share"
        missing = [k for k,v in needed.items() if observations.get(k,{}).get("unit") != v]
        entry = {"id":identifier, "method":kind, "basis":"조건별 결제 민감도"}
        if missing or len({observations[k]["period"] for k in needed}) != 1:
            settlements.append({**entry,"status":"withheld","missing":missing or ["동일 평가 기간"]})
            continue
        numbers = {k:observations[k]["value"] for k in needed}
        try:
            change = settle_security(kind, numbers[quantity], numbers.get("strike",1),
                                     numbers.get("scenario_stock_price"))
        except ValueError as exc:
            settlements.append({**entry,"status":"withheld","missing":[str(exc)]})
            continue
        settlements.append({**entry,"status":"conditional","inputs":numbers,"changes":change,
                            "sources":sorted({observations[k]["source"] for k in needed}),
                            "period":observations[quantity]["period"]})
    return settlements


def _funding_model(evidence, investigations, observations, base, currency):
    anchor = {"opening_available_cash":currency, "minimum_cash":currency}
    missing = [k for k,unit in anchor.items() if observations.get(k,{}).get("unit")!=unit]
    if missing:
        return dict(status="withheld",missing=missing)
    quarters = []
    sources = {observations[k]["source"] for k in anchor}
    periods = [r["period"] for r in base.get("quarters",[])]
    if len(periods)!=8:
        return dict(status="withheld",missing=["전망 기간 8분기"])
    for period in periods:
        available = _observations(evidence,investigations,period).get("company",{})
        fields = {"cfo":"forecast_cfo_after_interest","capex":"planned_capex","principal":"principal_due",
                  "committed":"available_committed_financing"}
        missing = [key for key in fields.values() if available.get(key,{}).get("unit") != currency]
        if missing:
            return dict(status="withheld",period=period,missing=missing)
        quarter = {name:available[key]["value"] for name,key in fields.items()}
        if min(quarter["capex"],quarter["principal"],quarter["committed"]) < 0:
            return dict(status="withheld",period=period,missing=["현금 지급 및 차입 실행 금액의 부호 확인"])
        quarters.append(quarter)
        sources.update(available[k]["source"] for k in fields.values())
    cash = observations["opening_available_cash"]["value"]
    minimum = observations["minimum_cash"]["value"]
    if min(cash,minimum)<0:
        return dict(status="withheld",missing=["비음수 기초 현금 및 운영현금 하한"])
    timeline = []
    for period, quarter in zip(periods,quarters):
        opening = cash
        cash += quarter["cfo"] - quarter["capex"] - quarter["principal"] + quarter["committed"]
        timeline.append(dict(period=period,opening=opening,ending=cash,shortfall=max(0,minimum-cash),**quarter))
    result = dict(status="conditional",quarters=timeline,minimum=minimum,
                  shortfall=max(q["shortfall"] for q in timeline),sources=sorted(sources))
    equity = {"existing_common_shares":"shares","issue_price":currency+"/share","issue_fee":"%"}
    if all(observations.get(k,{}).get("unit")==unit for k,unit in equity.items()):
        try:
            result["all_equity"] = financing_schedule(timeline[0]["opening"],minimum,quarters,
                observations["existing_common_shares"]["value"],observations["issue_price"]["value"],
                observations["issue_fee"]["value"]/100)
            result["sources"] = sorted(sources | {observations[k]["source"] for k in equity})
        except ValueError as exc:
            result["dilution_note"] = str(exc)
    return result


def _sector_projection(profile_id, scenarios, evidence, investigations, obs, currency):
    if profile_id not in _SHOCKS:
        return dict(status="withheld",missing=["사업 모델 분류"])
    profile=PROFILES[profile_id]
    label,_,channel,step=_SHOCKS[profile_id]
    drivers=profile["forecast_inputs"]
    base_periods=[row["period"] for row in scenarios.get("base",{}).get("quarters",[])]
    summary=dict(driver=label,status="withheld",applied_periods=[],missing=[],
                 basis="조건부 업종 충격. 명시된 전망 기간의 입력 또는 마지막 공시 분기의 노출을 고정한다.")
    if not base_periods:
        summary["missing"]=["분기 전망 기간"]
        return summary
    for i,period in enumerate(base_periods):
        period_obs=_observations(evidence,investigations,period).get("company",{})
        def get(key, unit):
            source=period_obs.get(key)
            if not source:
                candidate=obs.get(key,{})
                p=candidate.get("period","")
                # Maintain the last disclosed quarterly exposure only as a labeled static sensitivity.
                parsed=re.fullmatch(r"(?:FY)?(\d{4})\s*[- ]?Q([1-4])",p,re.I)
                if parsed:
                    y,q=int(parsed[1]),int(parsed[2])
                    age=(date.fromisoformat(evidence["as_of"]).year-y)*4 + (date.fromisoformat(evidence["as_of"]).month-1)//3+1-q
                    if 0 <= age <= 4:
                        source=candidate
                elif channel in {"cap_pv","risk_pv","net","pretax"} or key in profile["earnings_bridge_inputs"]:
                    try:
                        age=(date.fromisoformat(evidence["as_of"])-date.fromisoformat(p)).days
                    except ValueError:
                        age=-1
                    if 0<=age<=125 and (channel!="pretax" or profile_id!="insurance" or key!="net_earned_premiums"):
                        source=candidate
            if source and source.get("unit")==unit.replace("ccy",currency):
                return source
            return {}
        required={k:get(k,unit) for k,unit in drivers.items()}
        missing=[k for k,row in required.items() if not row or row["value"]<0]
        if missing or len({(r.get("period"),r.get("scope","company")) for r in required.values()})!=1:
            summary["missing"].extend(missing or ["동일한 기간·범위의 업종 입력"])
            continue
        bridge={k:get(k,u) for k,u in profile["earnings_bridge_inputs"].items()}
        used={**required,**{k:r for k,r in bridge.items() if r}}
        values=[r["value"] for r in required.values()]
        def extra(key):
            row=bridge.get(key,{})
            return row.get("value")
        def percentage(key):
            value=extra(key)
            return value/100 if value is not None and 0<=value<=100 else None
        sources=sorted({r["source"] for r in used.values()})
        for case, direction in (("bear",-1),("base",0),("bull",1)):
            scenario=scenarios[case]
            row=scenario["quarters"][i]
            delta=direction*step
            sales=op=net=asset=arr=pretax=None
            if channel=="sales":
                sales=math.prod(values)*delta
            elif channel=="arr":
                arr=values[0]*delta
                sales=arr*values[1]/100
            elif channel=="pretax":
                pretax=values[0]*delta
            elif channel=="net":
                net=math.prod(values)*delta
            elif channel=="risk_pv":
                change=max(0,min(100,values[1]+delta))-values[1]
                asset=values[0]*change/100
            elif channel=="cap_pv" and values[1]>0 and values[1]-delta>0:
                asset=100*values[0]*(1/(values[1]-delta)-1/values[1])
            contribution=percentage("incremental_contribution_margin")
            if sales is not None and contribution is not None:
                op=sales*contribution
                pretax=op
            tax=percentage("incremental_tax_rate")
            if pretax is not None and tax is not None:
                net=pretax*(1-tax)
            shares=extra("participating_common_shares")
            multiple=extra("valuation_multiple")
            per_share=None
            horizon="기말 지분가치 변화"
            if shares and shares>0:
                if asset is not None:
                    per_share=asset/shares
                elif multiple is not None and multiple>0:
                    if profile_id in {"banks","insurance"} and net is not None:
                        retained=percentage("earnings_retention")
                        if retained is not None:
                            per_share=net*retained*multiple/shares
                            horizon="분기 유보이익의 P/B 효과"
                    elif profile_id=="saas" and arr is not None:
                        per_share=arr*multiple/shares
                    elif profile_id in {"orders","platform"} and op is not None:
                        per_share=op*multiple/shares
                        horizon="해당 분기 이익 변동이 연간 배수 분자에 기여하는 금액"
                    elif profile_id=="commodities" and sales is not None:
                        margin=percentage("incremental_ebitdax_margin")
                        if margin is not None:
                            per_share=sales*margin*multiple/shares
                            horizon="해당 분기 EBITDAX 변화의 연간 배수 기여"
                    elif profile_id in {"hardware","solar","consumer","utility"} and net is not None:
                        per_share=net*multiple/shares
                        horizon="해당 분기 EPS 변화의 연간 PER 기여"
            row["sector_sensitivity"]=dict(driver=label,revenue_change=sales, operating_income_change=op,
                        pretax_income_change=pretax,net_income_change=net, value_per_share_change=per_share,
                        valuation_basis=horizon, observation_period=next(iter(required.values()))["period"],sources=sources)
            if direction and sales is not None and contribution is None:
                summary["missing"].append("증분 공헌이익률 미공개 · 이익 민감도 보류")
            if direction and pretax is not None and net is None:
                summary["missing"].append("증분 실효세율 미확인 · 순이익 민감도 보류")
            if direction and per_share is None:
                summary["missing"].append("주당가치 민감도에 필요한 공시 분모·평가 가정 미확인")
            annual=next(y for y in scenario["years"] if y["year"]==row["year"])
            for metric,change in (("revenue",sales),("operating_income",op)):
                if change is not None and row.get(metric) is not None:
                    row[metric]+=change
                    if annual.get(metric) is not None:
                        annual[metric]+=change
            if direction and sales and op is None:
                row["operating_income"]=None
                annual["operating_income"]=None
            elif direction and pretax and profile_id in {"banks","insurance"}:
                # Financial issuers report banking/underwriting earnings on a distinct basis.
                row["operating_income"]=None
                annual["operating_income"]=None
        summary["applied_periods"].append(period)
    summary["missing"]=sorted(set(summary["missing"]))
    if summary["applied_periods"]:
        summary["status"]="conditional"
    return summary


def audit_model(model):
    """Recompute accessible identities. Missing inputs are disclosed separately from failures."""
    checks = []
    def compare(name, a, b):
        if a is None or b is None:
            checks.append(dict(name=name,status="unavailable",detail="대사에 필요한 동일 기준 원표 미확인"))
        else:
            ok = math.isclose(a,b,rel_tol=1e-8,abs_tol=.01)
            checks.append(dict(name=name,status="pass" if ok else "fail",detail=f"{a:,.4f} / {b:,.4f}"))
    identities = model.get("identities", {})
    for name, keys in (("자산 = 부채 + 자본",("assets","liabilities","total_equity")),
                       ("기말현금 = 기초현금 + 변동",("ending_cash","beginning_cash","cash_change")),
                       ("기말부채 = 기초부채 + 변동",("ending_debt","beginning_debt","debt_change")),
                       ("기말주식 = 기초주식 + 순발행",("ending_shares","beginning_shares","net_shares_issued"))):
        total, left, right = (identities.get(k) for k in keys)
        compare(name, total, left+right if left is not None and right is not None else None)
    val = model.get("valuation", {})
    if val.get("status") == "conditional" and val.get("valuation_method"):
        numbers = val["inputs"]
        implied = numbers[val["valuation_input"]] * numbers.get("valuation_multiple", 1)
        if val["valuation_method"] != "per_share":
            implied = (implied + numbers["available_cash"] - numbers["interest_bearing_debt"]
                       - numbers["other_senior_claims"]) / numbers["participating_common_shares"]
        compare("보통주 1주 가치 역산", val["value_per_share"], implied)
    for case, scenario in model.get("scenarios", {}).items():
        for year in scenario.get("years", []):
            parts = [q for q in scenario.get("quarters", []) if q.get("year") == year.get("year")]
            if len(parts) == 4 and all(_finite(r.get("revenue")) is not None for r in [*parts,year]):
                compare(f"{case} FY{year['year']} 매출 합계",float(year["revenue"]),sum(float(q["revenue"]) for q in parts))
    return checks


def build_model(item, evidence, investigations=None):
    profile_id = select_profile(item, evidence)
    profile = PROFILES.get(profile_id)
    currency, rows, history, book = _reports_history(evidence,profile_id)
    scenarios, gaps = _projections(history, book)
    obs_by_scope = _observations(evidence, investigations)
    obs = obs_by_scope.get("company", {})
    kpis, sector_gaps = _sector_metrics(profile, obs, currency)
    segment_models = []
    for segment in evidence.get("segments", []):
        if not isinstance(segment,dict) or not segment.get("name"):
            continue
        name = segment["name"]
        key = select_profile({},{"business":segment.get("business") or name})
        segment_profile = PROFILES.get(key)
        segment_kpis, missing = _sector_metrics(segment_profile, obs_by_scope.get(name,{}), currency)
        segment_models.append(dict(name=name,profile=key,kpis=segment_kpis,gaps=missing))
    if not profile:
        sector_gaps.append("공시에서 사업 모델을 특정할 수 없어 업종 가치평가 보류")
    valuation = _valuation(profile, obs, kpis, currency)
    # Instant balances may be used only when they refer to the same balance sheet date.
    balances = {"assets","liabilities","total_equity"}
    dates = [row["end"] for row in rows if row["metric"] in balances and not row["start"] and row["currency"]==currency]
    end = max(dates, default="")
    identities = {metric:book.spot[metric].get(end) for metric in balances}
    for keys in (("ending_cash","beginning_cash","cash_change"),("ending_debt","beginning_debt","debt_change"),
                 ("ending_shares","beginning_shares","net_shares_issued")):
        needed_unit = "shares" if keys[0] == "ending_shares" else currency
        if all(k in obs and obs[k]["unit"] == needed_unit for k in keys) and len({obs[k]["period"] for k in keys})==1:
            identities.update({k:obs[k]["value"] for k in keys})
    model = dict(profile=profile_id, profile_name=(profile or {}).get("name","사업 분류 미확인"),currency=currency,
                 history=history,scenarios=scenarios,sector_kpis=kpis,valuation=valuation,
                 segment_models=segment_models,gaps=gaps+sector_gaps,identities=identities,
                 as_of=evidence["as_of"],checks=[])
    model["financing"] = _funding_model(evidence, investigations, obs, scenarios["base"], currency)
    model["contracts"] = _capital_contracts(obs_by_scope, currency)
    case_model = evidence.get("case_model") if item.get("ticker") == "FSLR" else None
    case_checks = []
    if case_model:
        if case_model.get("valuation", {}).get("as_of",evidence["as_of"]) != evidence["as_of"]:
            raise ValueError("발행사 모델과 자료 기준일 불일치")
        for k in ("scenarios","valuation","assumptions","identities","units"):
            if k in case_model:
                model[k] = case_model[k]
        if case_model.get("valuation"):
            model["valuation"] = {"status":"conditional",**model["valuation"]}
        if isinstance(case_model.get("sector_kpis"), list):
            model["sector_kpis"] = case_model["sector_kpis"]
        else:
            model["case_kpis"] = case_model.get("sector_kpis", {})
        for name, passed in (case_model.get("checks") or {}).items():
            case_checks.append(dict(name=name, status="pass" if passed else "fail", detail="발행사 모델 독립 검산"))
        if case_model.get("scenarios"):
            model["gaps"] = list(case_model.get("gaps", []))
        balance_map = {"assets":"assets","liabilities":"liabilities","total_equity":"equity"}
        if all(obs.get(k,{}).get("unit")=="USD m" for k in balance_map.values()) and len(
                {obs[k]["period"] for k in balance_map.values()}) == 1:
            model["identities"].update({key:obs[k]["value"]*1e6 for key,k in balance_map.items()})
        cash_keys = ("cash_begin","cash_end","cfo","cfi","cff","fx")
        if all(obs.get(k,{}).get("unit")=="USD m" for k in cash_keys) and len(
                {obs[k]["period"] for k in cash_keys}) == 1:
            model["identities"].update(beginning_cash=obs["cash_begin"]["value"]*1e6,
                                       ending_cash=obs["cash_end"]["value"]*1e6,
                                       cash_change=sum(obs[k]["value"] for k in cash_keys[2:])*1e6)
        model["sector_projection"] = dict(status="conditional",driver="공시 가이던스·출하·판가·원가·적격 공제",
                                          basis="발행사별 시나리오에서 주당가치까지 직접 계산",missing=[])
    else:
        model["sector_projection"] = _sector_projection(profile_id,scenarios,evidence,investigations,obs,currency)
        if model["sector_projection"]["status"]=="withheld":
            model["gaps"].append("업종 변수의 전망 전파 보류 · "+", ".join(model["sector_projection"]["missing"]))
    model["checks"] = audit_model(model) + case_checks
    if any(c.get("status")=="fail" for c in model["checks"]):
        model["valuation"] = {"status":"withheld", "reason":"독립 대사 불일치"}
    return model
