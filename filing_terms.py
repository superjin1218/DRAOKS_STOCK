"""Terms explicitly associated with an instrument, project, or customer contract in one filing sentence."""
import re
from decimal import Decimal


N = r"\d[\d,]*(?:\.\d+)?(?:\s+(?:million|billion|thousand))?"
MONEY = rf"(?:(?:US|C|A|HK|S)?\$\s*|(?:USD|EUR|GBP|CAD|JPY|RMB|CNY)\s*|[€£¥]\s*){N}"
WHEN = (r"(?:Q[1-4]\s*(?:of\s+)?20\d\d|(?:first|second|third|fourth) quarter (?:of )?20\d\d|"
        r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|"
        r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+(?:\d{1,2},?\s+)?20\d\d|"
        r"(?:early |late |mid[- ]|the end of )?20\d\d)")
VOLUME = rf"{N}\s+(?:metric\s+)?(?:wafers?|tonnes|tons|units|vehicles|beds|berths|liters?|barrels|megawatts?|gigawatts?|MW|GW)(?:\s+(?:per (?:year|month|day|week)|annually|a year))?"
RULES = {
    "dilution": [
        ("exercise_price","워런트 행사가",rf"(?:exercise price (?:of |is |was |equal to )?|exercisable at (?:a price of )?)({MONEY}(?:\s+per (?:common |ordinary )?share)?)"),
        ("exercise_price","워런트 행사가",rf"({MONEY}(?:\s+per (?:common |ordinary )?share)?)\s+exercise price"),
        ("conversion_price","전환가",rf"conversion price (?:of |is |was |equal to )?({MONEY}(?:\s+per (?:common |ordinary )?share)?)"),
        ("conversion_rate","전환 비율",rf"conversion rate (?:of |is |was )?({N}\s+(?:shares of (?:common|ordinary) stock|(?:common |ordinary )?shares) per {MONEY})"),
        ("outstanding_principal","미상환 원금",rf"({MONEY})\s+(?:in |of )?(?:aggregate )?principal amount of (?:our |the )?outstanding (?:convertible|exchangeable)"),
        ("potential_shares","발행·전환 조항상 주식 수",rf"(?:exercisable for|convertible into|to purchase|issuable upon (?:exercise|conversion)(?: of (?:these|the) (?:warrants|notes))? (?:was|were|is|are))\s+(?:up to |an aggregate of )?({N})\s+(?:shares of (?:our |its |the )?(?:common|ordinary) stock|(?:common |ordinary )?shares)"),
        ("outstanding_balance","미행사 잔량에 대한 공시",r"\b(all (?:of (?:the |our )?)?outstanding (?:pre[- ]funded |public |private placement )?warrants (?:were|had been|have been) (?:exercised|redeemed|cancelled)|no (?:pre[- ]funded |public |private placement )?warrants (?:were |remain |are )?outstanding)\b"),
        ("shares_issued_on_exercise","행사 후 실제 발행 주식 수",rf"(?:upon (?:such )?exercise|(?:warrants (?:had been |were )?exercised).{{0,140}}?\b(?:we|the company))[,\s]+issued\s+({N})\s+(?:shares of (?:our |its |the )?(?:common|ordinary) stock|(?:common |ordinary )?shares)"),
        ("maturity","만기·행사 종료",rf"(?:expire[sd]?|mature[sd]?|maturity date (?:is|of))\s+(?:on |in )?({WHEN})"),
        ("instrument_event","공시 당시 증권 상태",r"\b(issued (?:pre[- ]funded )?warrants|warrants (?:were |had been )?(?:exercised|redeemed|expired)|(?:no|zero) warrants (?:were |remain )?outstanding)\b"),
        ("settlement","결제·행사 조건",r"\b(cashless exercise|cash settlement|net share settlement|settled in cash|settled in (?:cash or shares|shares of (?:our )?common stock))\b"),
    ],
    "expansion": [
        ("project_cost","증설 투자비",rf"(?:project cost|construction costs?|capital investment|total investment|investment) (?:of |is |was |will be )?(?:approximately |up to )?({MONEY})"),
        ("project_spend","프로젝트 지출",rf"(?:invest(?:ed|ing)?|spen[dt](?:ing)?)\s+(?:approximately |up to )?({MONEY})\s+(?:in|on|to (?:construct|build|expand))"),
        ("completion","준공 예정·완료 시점",rf"(?:complet(?:ed|ion)(?: (?:is|was|expected|scheduled|for|of construction)){{0,3}}|operational)\s+(?:by |in |on |for )({WHEN})"),
        ("start_of_production","가동 예정·개시 시점",rf"(?:commercial production|operations|production) (?:is |are )?(?:expected to |scheduled to )?(?:begin|start|commence)[sd]? (?:by |in |on )?({WHEN})"),
        ("added_capacity","추가되는 생산능력",rf"(?:increas\w*|expand\w*)\s+(?:(?:production |manufacturing |annual )?capacity)\s+by\s+(?:approximately )?({VOLUME})"),
        ("capacity_at_completion","증설 후 생산능력",rf"(?:capacity (?:will (?:reach|be|increase to)|to|of)|capable of producing)\s+(?:approximately |up to )?({VOLUME})"),
        ("ship_commitments","신조선 계약 지출 일정",r"new ship (?:contractual |growth )?capital commitments (?:were|are)\s+([^;]{16,340})"),
    ],
    "customers": [
        ("customer_name","공시된 계약 상대",r"(?:supply|offtake|capacity reservation|purchase and sale) agreement(?:\s*\([^)]{1,90}\))? with\s+((?-i:[A-Z][A-Za-z0-9&'’-]*(?:\s+[A-Z][A-Za-z0-9&'’.-]*){0,5}))"),
        ("contract_value","공시된 계약 금액",rf"(?:contract value|aggregate consideration|minimum purchase commitment|total consideration) (?:of |is |was |will be )?(?:approximately |up to |at least )?({MONEY})"),
        ("contract_term","계약 기간",rf"(?:for (?:an initial |a )?term of|for a period of|with a term of)\s+({N}\s+(?:years?|months?))"),
        ("contract_end","계약 종료 시점",rf"(?:expires?|through|until)\s+(?:on |in )?({WHEN})"),
        ("contract_change","계약 변경",r"\b(terminated|cancelled|canceled|amended|extended|renewed)\b"),
    ],
}
RULES={topic:[(key,label,re.compile(rule,re.I)) for key,label,rule in rows] for topic,rows in RULES.items()}
CONTEXT={
    "dilution":re.compile(r"\bwarrants?\b|convertible (?:notes?|senior|debt|debentures?|bonds?)|exchangeable notes?|conversion price",re.I),
    "expansion":re.compile(r"\b(?:expansion|expand\w*|new plant|new factor\w*|new manufacturing|new facilit\w*|construction of|production capacity|commercial production|new ships?|shipbuilding|newbuild)\b",re.I),
    "customers":re.compile(r"\b(?:supply|offtake|capacity reservation|purchase and sale) agreement|commercial (?:customer|contract)|customer contract",re.I),
}
BEFORE=re.compile(rf"({N})\s+(?:common |ordinary )?shares (?:of common stock )?outstanding "
                  r"(?:immediately )?(?:prior to|before) (?:such |the )?(?:exercise|conversion)",re.I)


def quantity(text):
    n,*suffix=re.search(N,text,re.I)[0].replace(",","").lower().split()
    return Decimal(n)*{"thousand":1000,"million":10**6,"billion":10**9}.get(" ".join(suffix),1)


def extract(blocks):
    for i,block in enumerate(blocks):
        if len(block)<24:
            continue
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])|[;\n]",block):
            sentence=" ".join(sentence.split())
            if not 24<=len(sentence)<=1800:
                continue
            for topic,context in CONTEXT.items():
                if not context.search(sentence):
                    continue
                fields={}
                for key,label,regex in RULES[topic]:
                    hits=list(regex.finditer(sentence))
                    if key=="contract_change" and re.search(r"\b(?:may|might|could|can|unless|if|not yet|right to|subject to)\b",sentence,re.I):
                        continue
                    matches=set()
                    for m in hits:
                        value=m[1].strip().rstrip(".,")
                        qualifier=re.search(r"\b(up to|at least|approximately)\s*$",sentence[max(0,m.start(1)-16):m.start(1)],re.I)
                        if qualifier and value[:1] in "$0123456789€£¥":
                            value=qualifier[1]+" "+value
                        matches.add(value)
                    if len(matches)==1:
                        fields[key]=label,matches.pop()
                if "customer_name" in fields:
                    role="계약 상대의 매수·매도 역할 미확인"
                    if re.search(r"commitment to purchase|agreed to buy from us|we (?:agreed to sell|will supply)",sentence,re.I):
                        role="구매 약정 원문 확인"
                    elif re.search(r"we (?:agreed to purchase|will buy|will purchase) from|agreed to sell to us",sentence,re.I):
                        role="발행사 측 구매 원문 확인"
                    fields["counterparty_role"]="계약 상대 역할",role
                if "potential_shares" in fields and (denom:=BEFORE.search(sentence)):
                    potential,prior=quantity(fields["potential_shares"][1]),quantity(denom[1])
                    issuer_warrants=re.search(r"\b(?:we|the company) (?:issued|had|has)|\bour (?:outstanding )?warrants|shares of (?:our|the company.s) common stock",sentence,re.I)
                    if (prior>0 and potential>0 and issuer_warrants and not
                            re.search(r"cash settlement|cashless|net share|either cash|at (?:our|its) option",sentence,re.I)):
                        rate=100*potential/(prior+potential)
                        fields["full_exercise_dilution"]="전량 신주 발행 가정 희석률",f"{rate:.2f}% ({potential:,} / ({prior:,} + {potential:,}))"
                for key,(label,value) in fields.items():
                    yield topic,key,f"원문 단락 {i+1}",label,value,sentence
