1. 첨부 리포트에서 가져와야 하는 것은 분석의 연결 방식이야
첨부는 2026년 11월 19일 기준 한화솔루션 39페이지 리포트였어. 특히 다음 연결이 중요했어.
제품가격과 수요 → 실제 판매량 → 원가·수율·정책 혜택 → 영업이익 → 이자와 현금 → 주식수 → 주당가치

산업 설명만 풍부한 것도 아니고, 재무비율만 나열한 것도 아니야. 산업에서 일어난 변화가 회사의 이익과 주주가치에 어떻게 반영되는지 연결하고 있어.

또 원본에는 자동화할 때 반드시 보존해야 할 구분이 있었어.
- 조건부 정상화 이익과 특정 연도의 실적 전망을 구별함.
- EPS 계산에서 우선주·자사주·주식수 기준을 따로 설명함.
- 현금흐름 계산에서 이미 반영된 이자를 다시 빼지 않도록 조정함.
- 이미 납입된 증자금의 미사용 잔액을 현금에 중복해서 더하지 않음.
이런 구분이 리포트 생성기의 품질을 결정해.  

따라서 목표는 39페이지 분량의 조사를 수행하더라도, 독자가 읽는 본문은 14페이지로 정리하는 것이야. 상세 계산과 출처는 사이트에서 펼쳐보게 만들면 돼.
2. 전체 구조는 이렇게 잡는 게 좋아
이전에 정리했던 Blue Alpha의 React·TypeScript + LangGraph + Redis/Postgres + Qdrant 구성을 연결 기준으로 잡았어. 현재 저장소를 직접 확인한 것은 아니므로, 아래 모듈과 인터페이스는 기존 코드에 맞춰 붙이는 설계안이야.
#chatgpt-mermaid-_r_2or_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;fill:rgb(13, 13, 13);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-_r_2or_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_2or_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_2or_ .error-icon{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_2or_ .error-text{fill:rgb(13, 13, 13);stroke:rgb(13, 13, 13);}#chatgpt-mermaid-_r_2or_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-_r_2or_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-_r_2or_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-_r_2or_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-_r_2or_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-_r_2or_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-_r_2or_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_2or_ .marker.cross{stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_2or_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;}#chatgpt-mermaid-_r_2or_ p{margin:0;}#chatgpt-mermaid-_r_2or_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_2or_ .cluster-label text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_2or_ .cluster-label span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_2or_ .cluster-label span p{background-color:transparent;}#chatgpt-mermaid-_r_2or_ .label text,#chatgpt-mermaid-_r_2or_ span{fill:rgb(13, 13, 13);color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_2or_ .node rect,#chatgpt-mermaid-_r_2or_ .node circle,#chatgpt-mermaid-_r_2or_ .node ellipse,#chatgpt-mermaid-_r_2or_ .node polygon,#chatgpt-mermaid-_r_2or_ .node path{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_2or_ .rough-node .label text,#chatgpt-mermaid-_r_2or_ .node .label text,#chatgpt-mermaid-_r_2or_ .image-shape .label,#chatgpt-mermaid-_r_2or_ .icon-shape .label{text-anchor:middle;}#chatgpt-mermaid-_r_2or_ .node .katex path{fill:#000;stroke:#000;stroke-width:1px;}#chatgpt-mermaid-_r_2or_ .rough-node .label,#chatgpt-mermaid-_r_2or_ .node .label,#chatgpt-mermaid-_r_2or_ .image-shape .label,#chatgpt-mermaid-_r_2or_ .icon-shape .label{text-align:center;}#chatgpt-mermaid-_r_2or_ .node.clickable{cursor:pointer;}#chatgpt-mermaid-_r_2or_ .root .anchor path{fill:rgb(143, 143, 143)!important;stroke-width:0;stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_2or_ .arrowheadPath{fill:rgb(143, 143, 143);}#chatgpt-mermaid-_r_2or_ .edgePath .path{stroke:rgb(143, 143, 143);stroke-width:1px;}#chatgpt-mermaid-_r_2or_ .flowchart-link{stroke:rgb(143, 143, 143);fill:none;}#chatgpt-mermaid-_r_2or_ .edgeLabel{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_2or_ .edgeLabel p{background-color:rgb(252, 252, 252);}#chatgpt-mermaid-_r_2or_ .edgeLabel rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_2or_ .labelBkg{background-color:rgba(252, 252, 252, 0.5);}#chatgpt-mermaid-_r_2or_ .cluster rect{fill:rgb(243, 243, 243);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_2or_ .cluster text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_2or_ .cluster span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_2or_ div.mermaidTooltip{position:absolute;text-align:center;max-width:200px;padding:2px;font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:12px;background:rgb(243, 243, 243);border:1px solid rgba(0, 0, 0, 0.1);border-radius:2px;pointer-events:none;z-index:100;}#chatgpt-mermaid-_r_2or_ .flowchartTitleText{text-anchor:middle;font-size:18px;fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_2or_ rect.text{fill:none;stroke-width:0;}#chatgpt-mermaid-_r_2or_ .icon-shape,#chatgpt-mermaid-_r_2or_ .image-shape{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_2or_ .icon-shape p,#chatgpt-mermaid-_r_2or_ .image-shape p{background-color:rgb(252, 252, 252);padding:2px;}#chatgpt-mermaid-_r_2or_ .icon-shape .label rect,#chatgpt-mermaid-_r_2or_ .image-shape .label rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_2or_ .label-icon{display:inline-block;height:1em;overflow:visible;vertical-align:-0.125em;}#chatgpt-mermaid-_r_2or_ .node .label-icon path{fill:currentColor;stroke:revert;stroke-width:revert;}#chatgpt-mermaid-_r_2or_ .node .neo-node{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_2or_ [data-look="neo"].node rect,#chatgpt-mermaid-_r_2or_ [data-look="neo"].cluster rect,#chatgpt-mermaid-_r_2or_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-_r_2or_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_2or_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-_r_2or_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-_r_2or_-gradient);stroke-width:1px;}#chatgpt-mermaid-_r_2or_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_2or_ [data-look="neo"].node .neo-line path{stroke:rgb(83, 154, 248);filter:none;}#chatgpt-mermaid-_r_2or_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-_r_2or_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_2or_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-_r_2or_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-_r_2or_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_2or_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-_r_2or_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_2or_ .node text{font-size:14px;font-weight:600;letter-spacing:normal;fill:rgb(65, 65, 65);}#chatgpt-mermaid-_r_2or_ .edgeLabels text{font-size:13px;font-weight:600;letter-spacing:-0.08px;fill:rgb(65, 65, 65);}#chatgpt-mermaid-_r_2or_ .node tspan[font-weight="normal"],#chatgpt-mermaid-_r_2or_ .edgeLabels tspan[font-weight="normal"]{font-weight:600;}#chatgpt-mermaid-_r_2or_ .edgeLabel .label rect{opacity:1;rx:13px;ry:13px;fill:rgb(252, 252, 252);stroke:rgb(219, 219, 219);stroke-width:1px;}#chatgpt-mermaid-_r_2or_ .node rect,#chatgpt-mermaid-_r_2or_ .node circle,#chatgpt-mermaid-_r_2or_ .node ellipse,#chatgpt-mermaid-_r_2or_ .node polygon,#chatgpt-mermaid-_r_2or_ .node path{fill:rgb(243, 243, 243);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_2or_ .node rect{rx:16px;ry:16px;}#chatgpt-mermaid-_r_2or_ .mermaid-decision .label-container{fill:rgb(249, 249, 249);stroke:rgb(219, 219, 219);stroke-dasharray:2,2;}#chatgpt-mermaid-_r_2or_ .edgePaths .flowchart-link{stroke:rgb(143, 143, 143);stroke-width:1px;stroke-linecap:round;stroke-linejoin:round;}#chatgpt-mermaid-_r_2or_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_2or_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}종목 페이지에서 리포트 요청종목·기준일·분석 범위 확정공시·시장자료 수집과 근거저장재무제표·회계 주석 분석산업·수주·가격·경쟁 분석부채·희석·자금조달 분석뉴스·가이던스·시장 예상공통 재무모델과 시나리오숫자·근거·논리 검증14페이지 리포트와 상세 근거문제 항목 재조사확인된 결과와 미확인 항목통과수정 가능핵심 자료 부족
핵심은 가운데 공통 재무모델이 있다는 점이야.

예를 들어 산업 에이전트가 “판매량이 증가한다”고 분석하면, 그 결과가 다음 항목에 함께 반영돼야 해.
- 매출 증가.
- 생산·재고·매출채권 증가.
- 필요한 운전자본 증가.
- 증설이 필요하면 CAPEX 증가.
- 자금이 부족하면 차입 또는 증자.
- 이자 또는 주식수 증가.
- 최종 EPS와 주당가치 변화.
매출 전망을 올리는 에이전트와 현금을 계산하는 에이전트가 다른 판매량을 쓰면 안 되는 구조로 만들어야 해.
3. 각 에이전트는 무엇을 담당할까?
다음 24개를 추천해. 모든 역할을 별도 서버나 별도 모델로 만들 필요는 없고, 담당 결과와 수정 권한을 분명히 나누는 것이 목적이야.
A. 자료와 회계: 6개
ID	에이전트	담당	필수 산출물
A00	총괄·연구계획	중요한 질문, 조사 범위, 업종 선택, 예산·재작업 관리	조사계획, 중요 쟁점, 실행할 분석 목록
A01	기업·증권 식별	티커·거래소·CIK·종류주식·ADR·회계연도 확인	정확한 기업·증권 식별표
A02	공시 수집·검토 범위	최신 공시, 정정본, 후속 공시, 첨부계약 확보	공시 목록, 버전 관계, 누락 자료
A03	재무제표 정규화	통화·단위·연간/분기·누적·연결/별도·정정 기준 통일	과거 재무 원장, 조정 내역
A04	주석·계약 검토	모든 주석 목록화, 중요한 계약 추적, 전문 담당 배정	주석 검토표, 발견사항, 미확인 항목
A05	이익의 질·회계 분석	일회성 손익, 비용자본화, 재고·충당금, 조정이익 검토	보고이익→분석상 이익 연결표
A04와 A05를 나누는 이유가 있어.

A04는 “빠뜨리지 않고 확인했는가”를 책임지고, A05는 “그 회계처리가 이익을 어떻게 보이게 하는가”를 판단하는 역할이야. 부채나 희석 관련 계약은 각각 A13·A14로 넘겨 깊게 분석하게 해.
B. 사업과 산업: 7개
ID	에이전트	담당	필수 산출물
A06	사업부·수익구조	제품·고객·지역·사업부별 돈 버는 방식	사업부별 매출·원가 구조
A07	최종 수요	고객 산업의 수요, 성장 동인, 경기 민감도	수요 전망과 근거
A08	공급·증설·쇼티지	생산능력·수율·재고·납기·경쟁사 증설	실질 공급능력과 부족 여부
A09	제품가격·원가·전가	벤치마크 가격이 실현단가·마진에 반영되는 방식	ASP·원가·스프레드 전망
A10	수주·잔고·매출 전환	수주 확정성·취소·납기·검수·진행률	수주잔고 증감표와 매출 전환 일정
A11	경쟁·진입장벽	고객 전환비용·인증·특허·원가·대체재	경쟁우위 근거와 약화 조건
A12	경영진·자본배분	증설·M&A·배당·자사주·보상·지배구조	투자수익성·자본배분 평가
여기서는 산업 전망을 문장으로 끝내지 않게 하는 것이 중요해.

A08의 결과가 “공급 부족이 예상된다”로 끝나면 부족해. 최소한 어떤 제품이, 어느 지역에서, 언제 부족하고, 해당 회사가 얼마나 팔 수 있는지까지 A18에 전달해야 해.
C. 재무위험과 전망: 7개
ID	에이전트	담당	필수 산출물
A13	부채·이자·약정	만기·금리·담보·차환·약정 위반 가능성	차입 원장, 이자·만기 일정
A14	자본구조·희석	CB·워런트·옵션·RSU·우선주·리픽싱	계약별 증권 원장, 희석 시나리오
A15	현금·조달 필요	가용현금·운전자본·CAPEX·상환·증자 필요액	분기별 현금 수지와 부족 시점
A16	뉴스·촉매	최근 사건의 중복 제거, 중요도·실적 영향	사건 일정과 모델 변경 요인
A17	가이던스·시장 예상	회사 전망, 개별 애널리스트 예상, 컨센서스 비교	전망 변경 이력과 차이
A18	재무예측 모델 책임자	사업부별 매출·이익·재무상태·현금흐름 통합	공식 예측 모델과 가정 원장
A19	가치평가·시나리오	업종에 맞는 DCF·배수·SOTP 및 민감도	기업가치→보통주 가치→주당가치
A18만 공식 예측 모델을 갱신하게 하는 게 좋아. 다른 에이전트는 변경 제안을 제출하고, 숫자를 각자 덮어쓰지 못하게 하는 거야.
D. 검증과 편집: 4개
ID	에이전트	담당	필수 산출물
A20	반증·논리 검토	투자 논리를 깨는 증거·조건·모순 찾기	반대근거, 반증 KPI, 재조사 요청
A21	독립 재무모델 감사	계산·대사·주식수·현금·부채 중복 확인	계산 오류와 발행 가능 여부
A22	독립 출처·인용 감사	원문이 실제로 해당 주장과 숫자를 지지하는지 확인	출처 검증 결과, 근거 부족
A23	편집·보고서 구성	검증된 내용의 우선순위·서술·표·페이지 구성	최종 보고서 데이터와 HTML/PDF
A20을 단순한 “무조건 반대하는 베어 에이전트”로 만들지는 않는 게 좋아. 근거를 가지고 어떤 가정이 깨질 수 있는지 확인하는 역할이어야 해.
4. 가장 먼저 만들어야 하는 것은 ‘공통 근거 원장’이야
에이전트가 많아지면 가장 자주 생기는 문제가 같은 숫자를 서로 다른 의미로 사용하는 것이야.

예를 들어 매출 100이라는 값에도 다음 정보가 붙어야 해.
- 어느 회사·사업부의 매출인지.
- 달러인지 원인지, 백만 단위인지.
- 분기인지 연간인지 누적인지.
- 연결인지 별도인지.
- 실제 실적인지 전망인지.
- 언제 공개됐는지.
- 정정 전인지 정정 후인지.
- 어느 문서의 어느 표·행에서 가져왔는지.
최소한 다음 연결을 저장해야 해.
원문 → 근거 문단·표 → 사실 → 계산·가정 → 주장 → 보고서 페이지

그리고 숫자의 성격을 아래처럼 나눠.
구분	의미
공시 실적	실제 발표된 수치
회사 가이던스	회사가 공식적으로 제시한 전망
개별 외부 예상	특정 애널리스트·기관의 예상
컨센서스	제공자·기준시점·집계 기준이 확인된 시장 예상
자체 가정	시스템이 채택한 판매량·가격·마진 등의 가정
계산 결과	사실과 가정에 명시된 산식을 적용한 값
개별 증권사 전망 한 개를 컨센서스라고 부르면 안 되고, 자체 추정치를 회사 가이던스로 표시해도 안 돼.

Postgres에는 이 원장을 저장하고, Qdrant는 관련 문단을 찾는 데 쓰면 돼. 벡터검색 결과를 최종 재무 숫자의 저장소로 사용하지 않는 구조를 권해.
5. SEC FOOTNOTE는 이렇게 읽게 해야 해
검색형 RAG만으로는 빠뜨릴 수 있어
“이 회사의 전환사채 위험을 찾아줘”라고 검색하면 관련 문단을 찾을 수는 있어. 하지만 검색되지 않은 중요한 주석이 없는지 확인하기 어렵다는 문제가 남아.

SEC의 Companyfacts API도 표준 taxonomy의 전사 단위 사실을 집계하므로, 회사 고유 태그·세그먼트·상세 계약조건을 모두 대체하지 못해. 기본 재무 수치와 원본 공시·주석·첨부계약을 함께 처리해야 해. EDGAR Application Programming Interfaces (APIs)
권장 절차
1. 연차보고서 전체의 주석 목록을 먼저 만든다.
2. 각 주석을 현금·매출·차입·자본·세금·우발채무 등으로 분류한다.
3. 이전 보고서와 비교해 새 조항과 금액 변화를 찾는다.
4. 중요한 계약을 참조하면 첨부계약까지 따라간다.
5. 결산일 이후 기준시점까지 나온 공시로 업데이트한다.
6. 각 항목에 검토 완료·문제 발견·미공개·자료 누락·미해결 상태를 남긴다.
여기서 “검토했는데 중요한 문제가 없었음”과 “자료를 못 구했음”은 전혀 다른 상태야.
반드시 포함할 주석 주제
영역	확인할 내용
현금	제한현금, 담보예치, 자회사·지역별 사용 제한
매출	인도·검수·진행률, gross/net, 반품·리베이트
운전자본	매출채권, 재고, 계약자산·부채, 공급자금융
이익의 질	일회성 이익, 반복 구조조정비, 비용자본화, SBC
차입	만기, 금리, 약정, 담보, 조기상환
자본	CB, 워런트, 옵션, RSU, 우선주
우발위험	소송, 보증, 구매약정, 손실계약
회계 신뢰성	정정, 내부통제 취약점, 감사 관련 사항, 계속기업
후속사건	신규 발행, 상환, 차환, 인수, 전망 변경
특히 회사가 조정이익에서 제외한 항목을 자동으로 일회성이라고 인정하면 안 돼. SEC도 반복적인 현금영업비용의 제외와 기간별 비일관적인 조정을 문제로 설명하고 있어. 회사 조정과 시스템의 분석상 조정을 따로 저장해야 해. Non-GAAP Financial Measures
6. 전환사채·워런트는 ‘계약별 원장’이 필요해
말한 “워런티”는 여기서는 신주인수권인 warrant로 해석했어. 제품보증 warranty와 보증충당부채는 회계 주석에서 별도로 다루면 돼.
희석 EPS만 보면 놓칠 수 있어
다음 세 가지를 분리해야 해.
1. 현재 실제 발행주식수.
2. 공시 diluted EPS에 사용한 가중평균 주식수.
3. 계약조건별 미래 경제적 희석 주식수.
실제 SEC 주석에는 순손실 때문에 잠재주식이 diluted EPS에서 제외된 사례가 있어. 따라서 기본 EPS와 희석 EPS가 같아도 잠재 희석이 클 수 있어. 일부 pre-funded warrant는 기본 EPS 분모에 이미 들어가므로 중복 가산도 확인해야 해. sec.gov
계약마다 저장할 항목
전환가·행사가만 저장하면 부족해.

잔여원금·잔여수량, 만기, 리픽싱, 가격 하한, 조기상환, 현금/주식/혼합결제, cashless 행사, 가득 조건, 전환 트리거, 이미 주식수에 포함됐는지까지 필요해.

그다음 동일한 시나리오에서 다음을 함께 계산해야 해.
시나리오	주식수 변화	현금·부채 변화
CB 전액 주식전환	전환주식 증가	전환 원금 소멸, 이후 이자 변경
CB 현금상환	전환주식 없음	상환 현금 필요
CB 원금 현금·초과분 주식결제	계약에 따른 초과분만 증가	원금 현금상환 반영
워런트 현금 행사	신주 증가	행사대금 유입
워런트 cashless 행사	계약상 순주식 증가	행사대금 유입 없음
기존 발행주식 재판매	재판매 자체로는 신주 증가 없음	회사 매각대금 유입 없음
실제 resale 공시에서도 기존 주주의 재판매와 cashless 행사에 따른 회사 현금유입을 구분하고 있어. sec.gov

CB를 주식으로 전환한다고 계산하면서 같은 원금의 상환 현금까지 남겨두면 위험을 중복 계산해. 반대로 만기 현금상환 시나리오에 전환주식까지 더하면 안 돼.

이 부분은 LLM이 문장으로 판단하게 하지 말고, 검증된 계산 함수로 처리해야 해.
7. 유상증자 위험은 ‘확률’보다 ‘부족 시점과 금액’부터 계산해야 해
이 부분이 특히 중요해.

에이전트에게 “유상증자 가능성을 평가해”라고만 하면 현금·적자·CAPEX를 보고 그럴듯한 등급을 만들 수 있어. 하지만 필요한 것은 다음 질문의 답이야.
계획대로 사업을 진행하면 현금이 언제 부족해지고, 얼마를 조달해야 하며, 그중 얼마가 주주 희석으로 이어질 수 있는가?

① 먼저 실제 쓸 수 있는 현금을 계산
현금과 현금성자산에 사용 가능한 유동 금융자산을 더하고, 해당 합계에 포함됐지만 사용할 수 없는 금액을 제외해.

단, 제한현금이 애초 별도 계정이면 다시 빼면 안 돼. 또한 기초 유동성에 포함한 단기금융자산을 나중에 매각했다고 새 자금유입으로 다시 더하지 않아야 해.
② 차입과 이자를 계약별로 계산
부채 장부가·상환원금·이자비용·현금지급이자는 서로 다를 수 있어. 실제 공시도 원금, 미상각 발행비용, 순장부가와 계약상 이자·상각비를 구분해. sec.gov

보고서에는 최소한 다음이 나와야 해.
- 향후 12개월 만기 원금.
- 현금 지급이자.
- 변동금리 상승 시 추가 부담.
- 차환금리 상승 시 부담.
- 실제 사용할 수 있는 미인출 한도.
- 약정 위반 시 인출 제한이나 조기상환 위험.
③ 분기별 현금 수지를 계산
CFO를 현금이자 차감 후로 통일했다면 기본 구조는 다음과 같아.
\[
\begin{aligned}
기말현금
={}&기초현금+영업현금흐름\\
&-설비투자-원금상환-기타필수지출\\
&+실제사용가능한확약차입+확정조달
\end{aligned}
\]
이미 CFO에 들어간 이자나 지출은 다시 차감하지 않아야 해.

향후 8개 분기를 기본으로 계산하고, 만기나 현금 부족이 임박하면 월별·지급일별로 세분화하는 게 좋아.
④ 부족액을 조달 방법별로 비교
현금 부족이 있다고 증자가 확정되는 것은 아니야.
- 차환.
- 추가차입.
- CAPEX 연기.
- 자산매각.
- 배당·자사주 중단.
- 유상증자.
각 대안의 가능성과 영향을 따로 계산해야 해. CAPEX를 줄여 현금을 확보했다면 증설·생산·매출 전망도 함께 낮춰야 하고.
간단한 예시
모두 설명용 가정이야.
항목	가정
기초 가용현금	1억 달러
매분기 CFO, 이자 차감 후	−1,000만 달러
매분기 CAPEX	500만 달러
4분기 만기 원금	8,000만 달러
4분기 사용 가능한 확약차입	2,000만 달러
최소 운영현금	2,000만 달러
추가 조달이 없으면 분기말 현금은 다음과 같아.

8,500만 → 7,000만 → 5,500만 → −2,000만 달러

최소 운영현금 2,000만 달러까지 유지하려면 순조달액 4,000만 달러가 필요해.

이를 발행가 4달러, 발행비용 5%로 전액 증자한다면:
\[
신주=\frac{4,000만}{4\times(1-0.05)}
\approx1,052.6만주
\]
기존 주식이 1억 주라면:
- 기존 대비 주식수 증가: 10.53%
- 기존 주주의 지분율 감소: 9.52%
다만 주당가치 하락률은 9.52%로 고정되지 않아. 신규 현금, 발행비용, 자금 사용과 미래 수익을 함께 반영해야 해.

이렇게 계산한 결과를 리포트에 넣어야 해. 근거 없이 “증자 확률 78%”라고 출력하는 기능은 뒤로 미루는 게 맞아.

또 shelf 등록이나 ATM 계약을 실제 발행 완료로 취급하면 안 돼. 실제 shelf prospectus에도 등록이 실제 매각을 뜻하지 않는다고 명시돼 있어. 등록·계약·가격 확정·납입·발행을 사건별로 관리해야 해. sec.gov
8. 수주·쇼티지·제품가격은 이렇게 실적 전망에 연결해
수주가 중요한 산업
수주 에이전트의 산출물은 “수주잔고가 증가했다”보다 깊어야 해.
- 확정 계약인가, 옵션·MOU인가?
- 취소 가능한가?
- 언제 인도·검수되는가?
- 매출은 인도 시점인가, 진행률에 따라 인식하는가?
- 고정가격 계약인가?
- 원가 상승을 고객에게 전가할 수 있는가?
- 선수금은 얼마나 받았는가?
- 이익이 나도 현금은 나중에 들어오는가?
수주잔고의 증감도 동일한 계약·사업부 범위로 계산해야 해. 회사 전체 매출을 수주잔고에서 빼면 안 돼.
공급 부족이 중요한 산업
“세계적으로 부족하다”는 표현만으로는 부족해.

제품 규격·지역·인도시점별 수요와 실질 공급능력을 비교해야 해. 설계능력에 가동률·수율·인증·물류 제약을 반영하고, 경쟁사의 증설 시점과 대체재도 봐야 해.

그리고 마지막에는 다음 질문에 답해야 해.
이 회사가 부족한 제품을 실제로 생산하고, 고객에게 팔아서, 현금을 남길 수 있는가?

가격 상승이 중요한 산업
가격 자료에는 다음 구분이 필요해.
- 현물가격과 계약가격.
- 제품 grade.
- 지역.
- 관측일과 인도월.
- 운임·관세 포함 여부.
- 통화와 단위.
글로벌 벤치마크 가격 +20%를 회사 ASP +20%로 복사하면 안 돼.

기존 고정가격 계약, 계약 갱신 비중, 제품 믹스, 할인, 환율, 헤지 등을 반영해야 해. 동시에 원재료가 더 올랐다면 매출은 늘어도 마진이 줄 수 있어.
9. 향후 매출·영업이익은 A18이 하나의 모델로 통합해야 해
제조업이라면 기본은 다음과 같아.
\[
사업부매출=외부판매량\times실현판매단가
\]
\[
영업이익=매출-매출원가-판매관리비-연구개발비+기타영업항목
\]
하지만 여기에서 끝내면 증자 위험과 연결되지 않아. 다음 연결도 필요해.
영업이익 → 순이익 → 비현금 조정 → 영업운전자본 → 영업현금흐름

예를 들어 판매량이 늘면 매출채권·재고가 늘어 현금을 더 쓸 수 있어. 따라서 회수기간, 재고일수, 지급기간, 선수금 조건을 모델에 넣어야 해.
전망 기간은 이렇게 제안해
- 과거: 8~12개 분기와 3개 연도
- 본문 전망: 향후 8개 분기와 3개 연도
- 가치평가: 업종·방법에 맞는 별도 장기 기간
- 시나리오: Base / Bull / Bear
그리고 반드시 구분해야 해.

“조건이 충족되면 연간 영업이익 1조원”과 “2027년 영업이익 1조원 예상”은 다른 결과야. 가동 시점·계약 갱신·판매 속도를 분기별로 반영해야 특정 연도 예상이 돼.

실제 미래에셋증권의 한화솔루션 리포트도 사업부별 분기 추정과 전망 변경, 순차입금·우선주·주식수를 반영한 SOTP를 함께 제시해. 삼성증권 리포트에서도 실제 실적과 예상의 차이, 가치평가 가정을 구분하고 있어. 이런 모델의 연결 방식을 참고하는 게 좋아. img.securities.miraeasset.com
10. 스킬은 40개, 업종 프로필은 12개로 나누자
공통 스킬 40개
스킬은 “너는 훌륭한 애널리스트야”라는 프롬프트가 아니라 입력·절차·출력·검증이 정해진 분석 방법이어야 해.
묶음	개수	포함할 스킬
수집·정규화·주석	8	기업 식별, 기준시점, 공시 탐색, 정정 비교, 표/XBRL 추출, 사실 정규화, 주석 목록, 첨부계약 추적
회계·사업·산업	8	회계 위험, 이익 조정, 사업부 경제성, 수요, 공급능력, 재고·납기, 실현단가, 원가 전가
수주·경쟁·자본구조	8	잔고 증감, 매출 전환, 경쟁우위, 자본배분, 만기·약정, 이자 스트레스, 전환조건, 희석
현금·전망·가치평가	8	가용현금·운전자본, 자금 수지, 뉴스 중복 제거, 가이던스 변경, 컨센서스 정규화, 실적예측, 3개 재무제표 연결, 가치평가
반증·검증·출력	8	시나리오·민감도, 반증, 출처 감사, 보고서 구성, 차트, PDF 검사, 회계모델 감사, 과거시점 평가
각 스킬에는 다음이 들어가야 해.
- 언제 실행하는가.
- 어떤 자료가 필수인가.
- 어떤 도구를 쓸 수 있는가.
- 어떤 순서로 분석하는가.
- 무엇을 추정해서는 안 되는가.
- 어떤 구조로 결과를 반환하는가.
- 어떤 검사를 통과해야 하는가.
40개 전체 이름과 소유 역할은 YAML에 넣어뒀어.
업종별 프로필 12개
업종마다 비슷한 스킬을 복제하지 말고, 공통 스킬에 적용할 KPI와 모델을 설정으로 나누는 게 좋아.
프로필	중요한 분석
수주 제조·방산·조선	수주잔고, 인도, 취소, 진행률, 손실계약
반도체·하드웨어	출하, ASP, 재고, 수율, 증설, 고객 집중
태양광·배터리	공급능력, 가동률, 가격, 정책, 관세, 증설 현금
SaaS	ARR, 유지율, 고객 확대, RPO, SBC
소비재·브랜드·유통	판매량, 채널, 재구매, 할인, 광고비, 재고
원자재·소재·에너지	상품가격, 생산량, 비용곡선, 스프레드, 헤지
바이오	임상·허가·상업화, 자금 소진, 증자
은행	대출·예금, 순이자마진, 충당금, 자본
보험	보험손익, 준비금, 자산운용, 자본
REIT·부동산	임대료, 공실, 만기, 자산가치, 차환
유틸리티·인프라	규제 수익, 투자계획, 계약, 부채
인터넷 플랫폼	이용자, 거래액, take rate, 광고, 기여이익
한 회사에 여러 사업이 있으면 사업부별로 여러 프로필을 적용하면 돼.

은행에 제조업의 순차입금/EBITDA를 적용하거나, 수주 없는 회사에 수주 페이지를 강제하는 일은 막아야 해.
11. 최종 리포트는 기본 14페이지가 적당해
페이지	내용
1	핵심 투자 논점 3개, 가장 큰 위험, 기준일, 조건부 가치 범위
2	사업부·제품·고객·지역별 돈 버는 구조
3	최종 수요와 산업의 변화
4	제품가격·공급·재고·경쟁
5	수주·고객·생산이 매출로 전환되는 과정
6	최근 실적, 가이던스, 시장 예상과의 차이
7	SEC/DART 주석과 이익의 질
8	가용현금·차입·이자·만기·약정
9	CB·워런트·SBC·증자에 따른 희석
10	매출·영업이익 전망의 핵심 가정
11	분기·연도 전망과 Base/Bull/Bear
12	가치평가와 주당가치
13	최근 뉴스, 촉매, 투자 논리를 바꾸는 조건
14	주요 출처, 계산 정의, 자료 기준일, 미확인 사항
15 선택	업종 특수 위험 심층 분석
10페이지로 만들 때는 관련 페이지를 합치고, 15페이지가 필요하면 업종 특수 분석을 추가하면 돼.

각 페이지는 핵심 주장 하나 + 이를 설명하는 표·차트 + 필요한 반증 조건을 중심으로 구성하는 게 좋아.

최종 작성은 하나의 ReportSpec에서 HTML과 PDF를 만들도록 해. 그래야 웹에서 본 숫자와 다운로드한 PDF의 숫자가 일치해.
12. 오픈소스는 무엇을 가져오면 좋을까?
공식 저장소와 문서를 확인해보니, 참고할 만한 프로젝트가 꽤 있어. 다만 역할이 달라.
프로젝트	가져올 부분	직접 보완할 부분
LangGraph	실행 단계, 체크포인트, 재개·재시도	금융 데이터 계약, 작업 접수·게시 관리
FinRobot	계산과 서술 분리, 금융 분석·감사 패턴	계약별 희석, 현금 부족, 산업별 추정의 적합성
TradingAgents	전문가별 역할과 Markdown 스킬 분리	사이트용 작업 관리와 금융 검증
GPT Researcher	질문 분해, 산업·뉴스 병렬 조사	회계·계약·수치 정합성
EdgarTools	SEC 공시·XBRL·검색·캐시	계약 의미 해석과 증권 원장
Docling	PDF 표·구조·읽기 순서·OCR	재무표의 의미·단위·각주 검증
OpenBB	데이터 제공자 연결	원본 공시 연결, 정의·시점·이용권 관리
Temporal	장기 작업의 수명·복구 관리	초기에는 필요성 확인 후 도입
LangGraph는 공식적으로 상태 보존과 재개, 오류 처리 기능을 제공하므로 기존 구성에 ReportGraph를 붙이는 기반으로 적합해. EdgarTools와 Docling은 각각 공시 접근과 문서 처리에 활용할 수 있어. docs.langchain.com
FinRobot은 특히 참고할 가치가 있어
현재 README는 9개 에이전트, 32개 계산 연산자, 56개 플레이북, 13개 장의 리포트를 설명하고 있어. 네가 만들려는 방향과 가까운 참고 사례야. GitHub

다만 실제 DCF 구현에는 데이터가 부족할 때 운전자본 가정을 매출의 1%로 넣는 경로도 있어.

따라서 코드로 계산됐다는 사실과 공시에서 확인됐다는 사실을 구분해야 해. 계산 엔진의 구조는 가져올 수 있지만, 그 안의 가정을 모든 회사에 그대로 적용하면 안 돼. GitHub

현재 TradingAgents도 주 에이전트가 전문 에이전트와 스킬을 사용하는 연구 구조를 설명하고 있고, GPT Researcher는 질문 분해와 병렬 조사를 제공해. 각각 역할 분리와 탐색 방식의 참고자료로 보면 좋아. GitHub

내 선택은 기존 LangGraph를 유지하면서 이 프로젝트들의 유용한 구성요소를 참고하는 것이야. 지금 단계에서 사이트 전체를 다른 저장소로 교체할 이유는 없어.

그리고 오픈소스 코드의 라이선스와 금융 데이터의 재배포 권리는 별개야. OpenBB 공식 문서도 이를 구분하고 있어. 사이트에서 제공할 자료에 맞춰 원문 저장·재배포·출처 표시 조건을 데이터에 함께 붙여두면 돼. OpenBB Python (V5)
13. 운영에서는 ‘버튼 누를 때 처음부터 전부 조사’하는 구조를 피하는 게 좋아
평소에 할 일
지원 종목의 공시를 미리 수집하고 다음을 저장해.
- 공시 원문과 버전.
- 재무제표.
- 주석 목록.
- 계약별 부채·증권 원장.
- 과거 가이던스와 실적.
사용자가 리포트를 요청했을 때
1. 기준일과 종목을 확정.
2. 저장된 자료 이후의 새 공시·뉴스·시세를 확인.
3. 필요한 업종·위험 분석을 실행.
4. 공통 모델 계산.
5. 독립 검증.
6. 보고서 구성과 PDF 생성.
이렇게 하면 매번 같은 10-K를 처음부터 읽는 비용을 줄일 수 있어.
실행 설정의 초기값
- 보고서 한 건당 4개 병렬 작업으로 시작.
- 부하 실험을 거쳐 8개까지 검토.
- 분석 수정은 최대 2회.
- 통신 오류 재시도는 별도.
- 서버 전체·사용자별·데이터 제공자별 상한을 추가.
이는 실측 성능을 보장하는 숫자가 아니라 초기 설정 제안이야.

SEC의 현재 지침은 여러 머신을 합해 사용자당 초당 10회 이하 요청을 요구하므로, 에이전트마다 따로 호출 제한을 두는 것만으로는 부족해. 공통 수집 서비스에서 전체 요청을 제한해야 해. Developer Resources

사용자 요청은 먼저 DB에 저장하고 바로 report_id를 반환해. 이후 작업이 진행되도록 만들어야 브라우저를 닫거나 연결이 끊겨도 이어갈 수 있어.
14. 검증은 ‘다른 LLM이 읽고 괜찮다고 말하는 것’보다 구체적이어야 해
다음 검사는 코드로 강제하는 게 좋아.
- 자산 = 부채 + 자본.
- 사업부 매출과 연결 매출의 대사.
- 기초 현금 + 변동 = 기말 현금.
- 부채 발행·상환·전환과 잔액의 일치.
- 주식 발행·전환·행사·소각과 주식수의 일치.
- 이자와 현금흐름의 중복 반영 여부.
- CB 전환 시 부채·주식수·현금의 일치.
- 매출·운전자본·CFO의 연결.
- CAPEX·유형자산·감가상각의 연결.
- 가치평가의 현금·부채·주식수가 같은 시점·시나리오인지.
- 모든 중요한 숫자에 출처 또는 계산식이 있는지.
- 표·차트·본문이 같은 모델 버전을 사용하는지.
그다음 출처 감사 에이전트가 링크의 존재뿐 아니라 그 원문이 실제로 주장을 지지하는지 확인해야 해.

공개 평가셋은 FinanceBench로 공시 근거 검색을, TAT-QA로 표·본문 결합 이해를 확인하는 데 참고할 수 있어. 하지만 이것만으로 희석·조달·예측 모델을 검증할 수는 없으므로 실제 계약과 공시를 포함한 별도 사례가 필요해. patronus-ai/financebench · GitHub

예측 성능은 당시 공개됐던 자료만 사용해 과거 시점을 재현하면서 평가해야 해. 나중에 나온 실적이나 정정 공시가 들어가면 실제 예측력을 평가할 수 없어.
15. 실제 개발 순서는 이렇게 권해
처음부터 40개 스킬 파일을 모두 채우기보다, 다음 순서로 연결을 완성하는 게 좋아.
1단계: 공시와 근거 원장
기업·증권 식별, 기준시점, 공시 목록, 재무 정규화, 주석 검토 범위를 만든다.

완료 기준: 어떤 숫자를 보여줘도 원문과 정의를 확인할 수 있음.
2단계: 재무위험
부채·전환사채·워런트, 이자, 가용현금, 자금 부족, 희석 시나리오를 연결한다.

완료 기준: 현금·부채·주식수의 이중계상 없이 조달 후 영향을 설명할 수 있음.
3단계: 산업과 전망
가격·수주·공급·경쟁 분석을 사업부별 실적예측에 연결한다.

완료 기준: 판매량·가격 가정을 바꾸면 매출·이익·현금·주당가치가 일관되게 바뀜.
4단계: 보고서와 서비스 운영
14페이지 템플릿, 근거 펼쳐보기, PDF, 비동기 실행, 비용 제한, 증분 갱신을 붙인다.

완료 기준: 보고서 숫자가 모델과 일치하고, 중요한 자료가 없을 때 그 한계가 분명하게 나타남.

이번에 만든 설계서와 YAML은 이 구현을 위한 명세야. 역할·스킬 참조와 개수, 현금·희석 예제는 검증했으며, 실제 사이트 코드와 에이전트를 배포한 상태는 아니야.

네가 원하는 리포트의 차별점은 결국 “가격이 오르고 수주가 늘어서 좋다”는 설명을, “그 성장이 현금으로 실현되고 조달과 희석을 거친 뒤 기존 주주에게 얼마나 남는가”까지 계산해주는 것에 있어. 이 연결을 먼저 완성하고, 그 위에 조사 범위와 에이전트를 확장하는 순서가 가장 적합해.