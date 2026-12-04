"""Source-bounded Codex investigations and an independent claim-by-claim review."""
import json
import re
from collections import Counter

from codex_bridge import run_agent
from report_methods import PROFILES, ROLES, SKILLS, select_profile


LANES = {
    "accounting": ("A04", "A05", "A12"),
    "industry": ("A06", "A07", "A08", "A09", "A10", "A11"),
    "capital": ("A13", "A14", "A15"),
    "events": ("A16", "A17"),
}
TOPICS = {
    "accounting": "accounting note loss inventory impairment cash tax recognition 주석 자본배분 회계",
    "industry": "product business sold market sales demand volume customer price backlog business 수주 출하 공급",
    "capital": "cash debt liquidity shares borrowing interest warrants financing maturity stock credit 현금 차입 주식",
    "events": "outlook guidance policy events guidance outlook news release earnings 예상 가이던스 전망",
    "challenge": "risk liquidity credit financing contract demand sensitivity assumptions 위험 반증 현금 계약",
}


def _norm(text):
    return " ".join(str(text or "").casefold().split())


def _text(source):
    return str(source.get("text") or source.get("quote") or "")


def _packet(evidence, lane):
    terms = set(TOPICS[lane].split())
    candidates = []
    for source in evidence["sources"]:
        original = _text(source)
        if not original.strip():
            continue
        parts = re.split(r"\n+|(?<=[.!?])\s+(?=[A-Z])", original)
        ranked = sorted(enumerate(parts), key=lambda t: -sum(w in t[1].casefold() for w in terms))
        excerpt = "\n".join(t[:1800] for _, t in ranked[:4])[:2600]
        score = sum(w in _norm(source.get("section", "") + " " + excerpt) for w in terms)
        candidates.append((score, {**{k: source.get(k, "") for k in ("id","title","published","section")}, "text": excerpt}))
    candidates.sort(key=lambda t: -t[0])
    # Keep room for more than one filing or provider in lengthy evidence inventories.
    used = Counter()
    selected = []
    text_sources = {}
    for _, entry in candidates:
        if used[entry["title"]] >= 5:
            continue
        excerpt = entry["text"]
        if excerpt in text_sources:
            del entry["text"]
            entry["same_text_as"] = text_sources[excerpt]
        else:
            text_sources[excerpt] = entry["id"]
        selected.append(entry)
        used[entry["title"]] += 1
        if len(selected) >= 22:
            break
    return selected


def _ground(row, sources):
    if not isinstance(row, dict):
        return False
    source = sources.get(str(row.get("source_id", "")))
    quote = _norm(row.get("quote"))
    return source is not None and 10 <= len(quote) <= 1100 and quote in _norm(_text(source))


def _context(source, quote):
    passage = " ".join(_text(source).split())
    words = " ".join(str(quote).split())
    start = passage.casefold().find(words.casefold())
    if start < 0:
        return ""
    return passage[max(0,start-280): start+len(words)+280]


def investigate(item, evidence, lane, roles, context=None):
    sources = {s["id"]: s for s in evidence["sources"]}
    excerpts = _packet(evidence, lane)
    if not excerpts:
        return {r: {"findings": [], "observations": [], "gaps": ["기준일까지 인용할 원문 없음"]} for r in roles}
    profile = PROFILES.get(select_profile(item,evidence), {})
    instructions = {key: {**ROLES[key], "skills": [SKILLS[x] for x in ROLES[key]["skills"]]} for key in roles}
    task = {
        "증권": item, "공개자료_마감": evidence["as_of"], "역할": instructions,
        "업종입력": profile, "독립검토대상": context, "원문": excerpts,
    }
    prompt = (
        '배정된 역할마다 투자자가 확인할 수 있는 한국어 결론 1개, 필요하면 중요한 누락 1개를 적으세요. '
        '주어진 자료 기준으로 각 결론의 근거가 되는 연속된 원문을 정확히 복사하세요. '
        '출처에 없는 결론은 gaps에만 쓰세요. 서로 다른 사업자·단위·기간을 섞지 마세요. '
        '판매량(sales volume), 물류상 출하량(shipments), 생산량 및 적격 판매량을 원문 용어대로 구분하세요. '
        '아래 role-id 키를 갖는 JSON으로 답하세요. 각 findings는 {claim,source_id,quote}, '
        'observations는 {metric,value,unit,period,source_id,quote,scope}입니다. 원문에 명시된 실제 수치만 넣으세요. '
        'metric은 업종입력 drivers·valuation_input 또는 아래 현금·부채 지표명을 사용하세요. '
        'scope는 company 또는 공시 사업부명입니다. CFO는 현금이자 차감 후, 확인되지 않은 0은 입력 금지입니다. '
        '현금 지표 opening_available_cash, minimum_cash, existing_common_shares, forecast_cfo_after_interest, '
        'planned_capex, principal_due, available_committed_financing. '
        '형식 {"Axx":{"findings":[],"observations":[],"gaps":[]}}. JSON 이외의 텍스트 금지.\n'
    )
    if any("same_text_as" in entry for entry in excerpts):
        prompt += "same_text_as는 해당 ID와 발췌문이 완전히 같다는 뜻입니다. 인용할 공시의 ID와 공개일을 사용하세요.\n"
    result = run_agent(" · ".join(ROLES[r]["name"] for r in roles),
                       prompt+json.dumps(task,ensure_ascii=False,separators=(",",":")),live=False)
    if isinstance(result.get("roles"),dict):
        result = result["roles"]
    if not any(isinstance(result.get(r),dict) for r in roles):
        raise ValueError("Codex가 배정한 역할의 분석을 반환하지 않았습니다.")
    work = {}
    for role in roles:
        row = result.get(role) or {}
        output = {"findings": [], "observations": [], "gaps": []}
        work[role] = output
        if not isinstance(row,dict):
            row = {}
        for field,required in (("findings","claim"),("observations","metric")):
            values = row.get(field)
            for obs in values[:8] if isinstance(values,list) else []:
                if _ground(obs,sources) and isinstance(obs.get(required),str) and obs[required].strip():
                    output[field].append({k: v for k,v in obs.items() if k in {
                        "claim","source_id","quote","metric","value","period","unit","scope"}})
                else:
                    output["gaps"].append("제시된 인용문 또는 원문 위치를 확인하지 못해 제외")
        if isinstance(row.get("gaps"),list):
            output["gaps"].extend(str(g)[:400] for g in row["gaps"][:3] if isinstance(g,str))
        if not row or not any(output.values()):
            output["gaps"].append("해당 역할에서 확인 가능한 근거 부족")
    return work


def review(investigations, evidence):
    """Only explicitly supported pairs survive, for both narrative and numerical inputs."""
    refs = {s["id"]:s for s in evidence["sources"]}
    pairs = []
    clean = {r: {"findings": [], "observations": [], "gaps": list(v["gaps"])} for r,v in investigations.items()}
    for role, result in investigations.items():
        for kind in ("findings","observations"):
            for row in result[kind]:
                src = refs[row["source_id"]]
                pairs.append(dict(id=str(len(pairs)+1),role=role,kind=kind,row=row,source=src["title"],
                                  original_context=_context(src,row["quote"]),
                                  section=src.get("section"),published=src["published"]))
    if not pairs:
        return clean, {}
    prompt = ('독립 출처 감사. 각 id의 원문 앞뒤 original_context도 읽고 row.claim 또는 row.metric, value, unit, period가 동일 row.quote에 의해 직접 '
              '뒷받침되는지 원문과 대조하세요. 매출·판매·물류상 출하·생산은 각각 다른 지표입니다. 방향/시점/단위/기업 오인·누락된 조건은 반려하세요. '
              '숫자 없는 주장도 인과관계의 과장이면 반려하세요. 모든 id를 빠짐없이 분류하세요. '
              '결과 {"accepted":["1",...],"rejected":{"2":"한국어 사유",...}}\n')
    payload = run_agent(ROLES["A22"]["name"],prompt+json.dumps(pairs,ensure_ascii=False),live=False)
    if not isinstance(payload.get("accepted"),list) or not isinstance(payload.get("rejected"),dict):
        raise ValueError("독립 감사 결과의 승인 및 반려 목록이 누락되었습니다.")
    accepted = {str(k) for k in payload["accepted"]}
    rejected = {str(k):str(v)[:350] for k,v in payload["rejected"].items()}
    repairs = {}
    for p in pairs:
        role, idx = p["role"], p["id"]
        if idx in accepted and idx not in rejected:
            clean[role][p["kind"]].append({**p["row"],"verified":True})
        else:
            reason = rejected.get(idx,"독립 감사에서 승인 여부 미확인")
            clean[role]["gaps"].append(reason)
            repairs.setdefault(role,[]).append(reason)
    return clean, repairs
