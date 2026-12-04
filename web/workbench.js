'use strict';
// Company filing, industry and forecast screens share the issuer's read-only API.
const Workbench = (() => {
  let symbol = '',
    industry = '',
    version = 0,
    observer = null,
    pack = null,
    forecast = null,
    returns = null;
  let returnMetric = 'dps',
    forecastMetric = 'revenue',
    forecastFrequency = 'year',
    packLoading = false,
    forecastLoading = false,
    forecastTimer = 0,
    priceRevision = 0;
  const seriesCache = new Map();
  const rowList = (v) => (Array.isArray(v) ? v : []);
  const fmt = (v, unit = '') =>
    Plots.numeric(v)
      ? Number(v).toLocaleString('ko-KR', { maximumFractionDigits: 3 }) + (unit ? ' ' + unit : '')
      : '—';
  const joined = (...values) => values.filter((v) => v !== undefined && v !== null && v !== '').join(' · ');
  const hint = (v) => '<p class="work-hint">' + safe(v) + '</p>';
  const wrap = (v) => '<div class="wrap">' + v + '</div>';
  const topicNames = {competition:'경쟁·점유율',dilution:'자본조달·희석',expansion:'증설·생산능력',customers:'고객·계약'};
  const actionNames = {issued:'발표',initiated:'최초 발표',raised:'상향',lowered:'하향',reaffirmed:'유지',withdrawn:'철회',updated:'수정'};
  function sectorWatch(items) {
    if (!items?.length) return '';
    return '<h3 class="subhead">이 사업에서 볼 지표</h3>' + table(['세부 사업', '지표', '실적과의 관계 · 확인 주기', '관측값 · 근거'], items.map(r => [
      wrap(safe(r.business)),wrap(safe(r.metric)),wrap(safe(joined(r.why,r.frequency))),
      wrap(rowList(r.observations).map(v => '<div>'+safe(joined(v.ticker,v.period,v.value,v.unit,v.basis,v.filed && '공시 '+v.filed)) +
        ' ' + link(v.source,'공시 ↗')+(v.quote?'<details><summary>원문 문장</summary>'+safe(v.quote)+'</details>':'')+'</div>').join('') ||
        safe(r.basis || '관측값 확인 대기')) + ' ' + link(r.source,r.source_label || '근거 ↗'),
    ]));
  }
  function marketShares(items) {
    if (!items?.length) return hint('기간·지역·측정 기준이 확인된 시장점유율 자료가 없습니다.');
    return table(['시장 · 지역','기간 · 측정 기준','점유율','근거'],items.map(r => [
      wrap((r.ticker?stockLink(r.ticker,r.ticker)+' · ':'')+safe(joined(r.market,r.geography))),safe(joined(r.period,r.basis)),safe(r.value),wrap(safe(r.quote)+' '+link(r.source,'원문 ↗')+' '+link(r.denominator_source,'시장 전체 원자료 ↗')),
    ]));
  }
  function financialChecks(d) {
    const f=d.financial || {};
    const rows=Object.entries(d.labels || {}).map(([key,label]) => {
      const p=f.metrics?.[key] || {};
      const citations=[...new Set([p.source,...rowList(p.sources)].filter(Boolean))];
      return [safe(label),Plots.numeric(p.value)?(p.unit==='배'?valueText(p.value,'multiple'):fmt(p.value,p.unit)):safe(p.status || '검토 대기'),
        safe(joined(p.start,p.period)),wrap(safe(joined(p.reason,p.filed && '공시 '+p.filed))+' '+citations.map((u,i)=>link(u,'원문 '+(i+1)+' ↗')).join(' '))];
    });
    return '<details><summary>재무지표와 산식 검산'+(f.asof?' · 종가 '+safe(f.asof):'')+'</summary>'+
      hint(f.filing_cutoff?'확인한 종가와 '+f.filing_cutoff+'까지 접수된 실적 공시를 사용합니다. 날짜를 선택해 검산하면 해당 종가일 전날까지의 공시가 적용됩니다.':
        '배수는 선택한 거래일의 종가와 그 전날까지 제출된 공시로 계산합니다.')+
      (f.audit?.['분모_대조']?hint(joined('후행 PER 원표 대조',f.audit['분모_대조'],f.audit['SEC_대조방법'])):'')+
      table(['지표','값 · 상태','재무 기간','산식 · 근거'],rows)+
      '<form id="historical-proof"><label>종가 기준일 <input type="date" required name="day" value="'+safe(f.asof || '')+'"></label> <button class="small-action">배수 검산</button></form><div id="proof-result" aria-live="polite"></div></details>';
  }
  function drawWindow(w) {
    const counts=joined(w.start+' ~ '+w.end,'목록 '+fmt(w.listed,'건'),'본문 확보 '+fmt(w.bodies_reviewed,'건'),
      '첨부 확보 '+fmt(w.exhibits_reviewed)+' / '+fmt(w.exhibits_listed),'본문·첨부 전체 확인 '+fmt(w.filings_reviewed,'건'));
    return '<h3 class="subhead">최근 3년 공시 원문</h3>'+hint(counts)+hint(joined(w.observed_through && '목록 기준일 '+w.observed_through,w.note))+
      ((w.structured_ownership || w.structured_financials)?hint(joined('접수번호 대조 정형 원자료','소유 신고 '+fmt(w.structured_ownership,'건'),'재무 XBRL '+fmt(w.structured_financials,'건'))):'')+
      '<p><a class="light-button" href="'+safe(api('/filings.csv'))+'" download>전체 공시·첨부 목록 CSV ↓</a></p>'+
      (w.source?link(w.source,'공시 목록 ↗'):'')+
      (w.evidence?.length?'<details open><summary>경쟁·희석·증설·고객 관련 공시</summary>'+table(['주제','공시일','원문 발췌'],w.evidence.map(r=>[
        safe(topicNames[r.topic] || r.topic),safe(r.filed),wrap(safe(r.quote)+' '+link(r.source,r.form+' ↗'))]))+'</details>':'')+
      (w.terms?.length?'<h3 class="subhead">공시에서 확인한 계약·증설·희석 조건</h3>'+table(['항목','공시값','발표일','근거'],w.terms.map(r=>[
        safe(joined(topicNames[r.topic],r.label)),safe(r.value),safe(r.filed),wrap(safe(r.quote)+' '+link(r.source,r.form+' ↗'))])):'')+
      (w.filings?.length?'<details id="filings-list"><summary>공시 목록 '+fmt(w.listed,'건')+'</summary><div id="filings-page">'+filingPage(w.filings,0,w.listed)+'</div></details>':'');
  }
  function filingPage(rows,offset,total) {
    return table(['종류','제출일','본문','첨부','원문'],rows.map(r=>[
      safe(r.form),safe(r.filed),r.body?'확보':'검토 대기',wrap((r.manifest?fmt(r.extracted)+' / '+fmt(r.exhibits):'목록 대조 중')+
        (r.attachments?.length?'<details><summary>첨부 원문</summary>'+r.attachments.map(a=>link(a.url,a.label || '첨부')).join('<br>')+'</details>':'')),link(r.url,'원문 ↗')]))+
      hint(fmt(offset+1)+'–'+fmt(offset+rows.length)+' / '+fmt(total))+
      (offset?'<button class="small-action" data-work="filings" data-offset="'+Math.max(0,offset-35)+'">이전 공시</button> ':'')+
      (offset+rows.length<total?'<button class="small-action" data-work="filings" data-offset="'+(offset+rows.length)+'">다음 공시</button>':'');
  }
  let filingRequest=0;
  document.addEventListener('toggle',e=>{
    if(e.target.id==='filings-list' && e.target.open && !e.target.dataset.started) {
      e.target.dataset.started='1';moreFilings(0);
    }
  },true);
  async function moreFilings(offset) {
    const stamp=version,seq=++filingRequest;
    try {
      const p=await request(api('/filings?offset='+offset+'&limit=35'));
      if(stamp===version && seq===filingRequest && $('#filings-page')) $('#filings-page').innerHTML=filingPage(p.rows,p.offset,p.total);
    } catch(e) { if(stamp===version) toast(e.message); }
  }
  function guidanceHistory(g) {
    const rows=rowList(g.rows);
    return '<details><summary>최근 3년 회사 가이던스 변경 이력 · '+fmt(rows.length,'건')+'</summary>'+
      hint(joined(g.status,'검토 자료 '+fmt(g.reviewed_documents,'건')))+(rows.length?table(['발표일','사업 · 대상 기간','항목 · 발표','값 또는 회사 발언','발표 후 실제 실적'],rows.map(r=>{
        const number=Plots.numeric(r.low)?[r.low, ...(Plots.numeric(r.high) && r.high!==r.low ? [r.high]:[])].map(n=>fmt(n)).join(' ~ '):'';
        return [safe(r.announced),safe(joined(r.scope==='company'?'전사':r.scope,r.period)),safe(joined(guidanceNames[r.metric] || r.metric,actionNames[r.action] || r.action || '발표',r.basis)),
          wrap(safe(joined(number && joined(number,r.currency,r.unit),r.quote))+' '+link(r.source,'회사 원문 ↗')),
          r.actual?wrap(safe(joined(fmt(r.actual.value,r.actual.currency),r.actual.status))+' '+link(r.actual.source,'실적 공시 ↗')):'—'];
      })):hint('확보한 자료에서 확인된 회사 가이던스가 없습니다.'))+'</details>';
  }
  let ownerOffset=0,ownerRequest=0;
  function drawActivity(a,offset=0) {
    ownerOffset=offset;
    const count=Plots.numeric(a.purchases)?fmt(a.purchases,'건'):'미확인';
    $('#insider-activity').innerHTML='<h3 class="subhead">3년 거래 원문과 정정 내역</h3>'+hint(joined('확인한 매수 '+count,'보유한 거래 '+fmt(a.total,'건'),a.status,
      a.through && '완결 분기 '+a.through,a.unresolved_amendments?'정정 대조 대기 '+fmt(a.unresolved_amendments,'건'):''))+
      (a.rows?.length?table(['거래일 · 공시일','거래자 · 직책','거래 · 보유 형태','주수 · 단가','공시'],a.rows.map(r=>[
        safe(joined(r.date,r.filed)),wrap(safe(joined(r.owner,r.role))),
        wrap(safe(joined(r.label || r.code,r.security,r.direct_indirect==='D'?'직접':r.direct_indirect==='I'?'간접':r.direct_indirect,
          Number(r.plan)===1?'10b5-1 계획 신고':'',r.review_state))),safe(joined(fmt(r.shares,'주'),fmt(r.price,'USD'))),link(r.source,r.form+' ↗')])):'')+
      (offset>0?'<button class="small-action" data-work="owners-prev">이전 거래</button> ':'')+
      (offset+a.rows.length<a.total?'<button class="small-action" data-work="owners-next">다음 거래</button>':'');
  }
  async function moreOwners(offset) {
    const stamp=version, seq=++ownerRequest;
    try {
      const a=await request(api('/insider-activity?limit=25&offset='+offset));
      if(stamp===version && seq===ownerRequest) drawActivity(a,offset);
    } catch(e) { if(stamp===version) toast(e.message); }
  }
  async function loadDiligence() {
    const stamp=version;
    const sections=['verified-financials','filing-window','guidance-history','insider-activity'];
    for(const id of sections) if($('#'+id)) $('#'+id).innerHTML=hint('최근 3년 검토 자료를 불러오는 중입니다.');
    try {
      const d=await request(api('/diligence'));
      if(version!==stamp) return;
      $('#verified-financials').innerHTML=financialChecks(d);
      $('#filing-window').innerHTML=drawWindow(d.window);
      $('#guidance-history').innerHTML=guidanceHistory(forecast?.guidance_history || d.guidance);
      drawActivity(d.insiders);
    } catch(e) {
      if(version===stamp) for(const id of sections) if($('#'+id)) $('#'+id).innerHTML=retry('reload-diligence',e.message);
    }
  }
  document.addEventListener('submit',async e=>{
    if(e.target.id!=='historical-proof') return;
    e.preventDefault();
    const target=$('#proof-result'),day=e.target.elements.day.value,stamp=version;
    target.textContent='종가와 공시 원표를 대조하는 중입니다.';
    try {
      const p=await request(api('/valuation-proof?day='+encodeURIComponent(day)));
      if(stamp!==version || e.target.elements.day.value!==day) return;
      const per=p.metrics?.per;
      target.innerHTML=hint(p.reason || joined('종가 기준일 '+p.asof,Plots.numeric(per?.price)?'종가 '+fmt(per.price,'USD'):'',per?.shares_date && '주식 수 기준일 '+per.shares_date))+(p.audit?hint(joined('종가 '+p.audit['종가_대조'],'시가총액 '+p.audit['SEC표지_시총대조'],'보통주 순이익 '+p.audit['분모_대조'])):'')+
        '<p id="historical-price-window" data-date="'+safe(p.asof)+'"></p>'+
        (Object.keys(p.metrics).length?table(['배수','값','시가총액 (USD)','분모 · 통화','분모 기간 · 공시일'],Object.entries(p.metrics).map(([k,v])=>[
          safe(k.toUpperCase()),Plots.numeric(v.value)?valueText(v.value,'multiple'):safe(v.reason),fmt(v.market_cap),wrap(safe(joined(fmt(v.denominator,v.currency),v.currency && v.currency!=='USD' && v.fx?'1 '+v.currency+' = '+v.fx+' USD':''))),
          wrap(safe(joined(v.start&&'시작 '+v.start,v.period&&'결산 '+v.period,v.filed&&'공시 '+v.filed))+' '+link(v.source,'공시 ↗'))])):'');
      showHistoricalPriceWindow();
    } catch(err) { if(stamp===version) target.textContent=err.message; }
  });
  const localHref = (param, value) => '/?' + param + '=' + encodeURIComponent(value);
  function industryLink(code, label) {
    return code
      ? '<a class="industry-link" href="' + safe(localHref('industry', code)) + '">' + safe(label) + ' ↗</a>'
      : safe(label);
  }
  function stockLink(code, label) {
    return code
      ? '<a class="industry-link" href="' +
          safe(localHref('ticker', code)) +
          '">' +
          safe(label || code) +
          '</a>'
      : safe(label);
  }
  function retry(kind, message) {
    return (
      '<div class="empty">' +
      safe(message) +
      ' <button class="small-action" data-work="' +
      kind +
      '">다시 조회</button></div>'
    );
  }
  function reset() {
    version++;
    clearTimeout(forecastTimer);
    observer?.disconnect();
    symbol = '';
    industry = '';
    pack = null;
    forecast = null;
    priceRevision = 0;
    returns = null;
    seriesCache.clear();
    returnMetric = 'dps';
    forecastMetric = 'revenue';
    forecastFrequency = 'year';
    packLoading = false;
    forecastLoading = false;
  }
  function open(ticker, code) {
    reset();
    symbol = ticker;
    industry = code || '';
    if (industry) {
      loadIndustry();
      return;
    }
    if (!symbol) return;
    loadDiligence();
    for (const id of [
      'business-lines',
      'indicator-content',
      'evidence-content',
      'peer-content',
      'shareholder-content',
      'forecast-content',
    ])
      $('#' + id).innerHTML = hint('자료를 불러오는 중입니다.');
    $('#indicator-download').href = api('/indicators.csv');
    $('#peer-download').href = api('/peers.csv');
    const routeVersion = version;
    observer = new IntersectionObserver(
      (entries, currentObserver) => {
        if (routeVersion !== version) return;
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          currentObserver.unobserve(entry.target);
          if (entry.target.id === 'outlook') loadForecast();
          else loadPack();
        }
      },
      { rootMargin: '100px' },
    );
    for (const id of ['business-lines', 'indicators', 'evidence', 'peers', 'outlook'])
      observer.observe($('#' + id));
    if (location.hash === '#outlook') loadForecast();
  }
  async function loadPack(force = false) {
    if (!symbol || packLoading || (!force && pack)) return;
    const stamp = version;
    packLoading = true;
    try {
      const result = await request(api('/industry-research'));
      if (version !== stamp) return;
      pack = result;
      renderPack();
    } catch (e) {
      if (version === stamp)
        for (const id of ['business-lines', 'indicator-content', 'evidence-content', 'peer-content'])
          $('#' + id).innerHTML = retry('reload-pack', e.message);
    } finally {
      if (version === stamp) packLoading = false;
    }
  }
  function renderPack() {
    const review = pack.classification_review;
    const removed = rowList(pack.classification_history);
    const changes = rowList(pack.filing_business_changes);
    $('#business-lines').innerHTML = (review ? hint(joined(review.label, review.reason, review.documents ? '검토 원문 ' + review.documents + '건' : '')) + link(review.source, '판정 근거 ↗') : '') +
      (review?.state === 'reviewed_unresolved' && review.review_excerpt ? '<details><summary>검토한 사업 설명</summary>' + safe(review.review_excerpt) + ' ' + link(review.excerpt_source, '공시 ↗') + '</details>' : '') +
      businessTable(pack.businesses) +
      (changes.length ? '<h3 class="subhead">공시에서 확인한 사업 변동</h3>' + table(['사업 변동','공시일','근거'], changes.map(r => [safe(r.detail),safe(r.date),wrap(safe(r.quote)+' '+link(r.source,'원문 ↗'))])) : '') +
      (removed.length ? '<details><summary>이전 분류 근거</summary>' + table(['사업', '공시일', '현재 분류에서 제외한 날', '원문'], removed.map(r => [safe(r.detail), safe(r.date), safe(r.retired), link(r.source, '당시 공시 ↗')])) + '</details>' : '');
    $('#indicator-content').innerHTML = sectorWatch(pack.sector_watch)+indicatorList(pack.indicators, pack.indicator_coverage);
    $('#evidence-content').innerHTML = filingReview(pack.filing_review);
    const disclosures=rowList(pack.competition_disclosures);
    $('#peer-content').innerHTML = peerComparison(pack.peer_comparison)+
      (disclosures.length?'<details><summary>회사가 직접 언급한 경쟁사</summary>'+table(['공시일','비교 근거'],disclosures.map(r=>[
        safe(r.filed),wrap(safe(r.quote)+' '+link(r.source,'공시 ↗'))]))+'</details>':'')+
      '<h3 class="subhead">제품 시장점유율</h3>'+marketShares(pack.market_share_evidence);
  }
  const marketRelations = {
    direct: '해당 시장 영위',
    adjacent: '인접 제품·서비스',
    contracted: '계약 체결',
    project: '개발·탐사 단계',
  };
  const marketScopes = { company: '회사 전체', segment: '사업 부문·제품', project: '프로젝트' };
  function roleDetails(r, fallback = '') {
    const group = r.label || r.name || r.product || r.code || '';
    const source = r.source || r.url;
    return (
      '<div class="issuer-role">' +
      (group ? (r.code === industry ? '<b>' + safe(group) + '</b>' : industryLink(r.code, group)) : '') +
      (r.stage || r.scope || r.relation || fallback
        ? '<small>' +
          safe(
            joined(
              r.stage,
              marketRelations[r.relation || fallback] || r.relation || fallback,
              marketScopes[r.scope] || r.scope,
            ),
          ) +
          '</small>'
        : '') +
      (r.detail ? '<p>' + safe(r.detail) + '</p>' : '') +
      (source || r.date
        ? '<small>' + safe(r.date || '') + ' ' + link(source, '근거 원문 ↗') + '</small>'
        : '') +
      (r.quote ? '<details><summary>공시 근거 보기</summary>' + safe(r.quote) + '</details>' : '') +
      '</div>'
    );
  }
  function drawMembers(members) {
    const target = $('#industry-companies');
    if (!members.length) {
      target.innerHTML = emptyMarkup('이 업종에 연결된 미국 상장 종목이 없습니다.');
      return;
    }
    const typed = members.some((c) => c.roles?.length);
    const rels = [
      ...new Set(
        members.flatMap((c) => rowList(c.roles).map((r) => r.relation || c.relation)).filter(Boolean),
      ),
    ];
    const stages = [...new Set(members.flatMap((c) => rowList(c.roles).map((r) => r.stage)).filter(Boolean))];
    function select(id, label, options, names) {
      if (options.length < 2) return '';
      return (
        '<label>' +
        label +
        ' <select id="' +
        id +
        '"><option value="">전체</option>' +
        options.map((k) => '<option value="' + safe(k) + '">' + safe(names[k] || k) + '</option>').join('') +
        '</select></label>'
      );
    }
    target.innerHTML =
      (typed
        ? '<div class="member-filters">' +
          select('member-relation', '참여 유형', rels, marketRelations) +
          select('member-stage', '사업 단계', stages, {}) +
          (members.some((c) => !c.roles?.length)
            ? '<label><input type="checkbox" id="member-verified"> 공시 역할이 있는 기업만</label>'
            : '') +
          '</div>'
        : '') + '<div id="member-list"></div>';
    function draw() {
      const rel = $('#member-relation')?.value,
        stage = $('#member-stage')?.value;
      const rows = members
        .map((c) => ({
          ...c,
          filtered: rowList(c.roles).filter(
            (r) => (!rel || (r.relation || c.relation) === rel) && (!stage || r.stage === stage),
          ),
        }))
        .filter((c) => (!rel && !stage && !$('#member-verified')?.checked) || c.filtered.length);
      $('#member-list').innerHTML =
        hint(fmt(rows.length, '개 종목')) +
        (rows.length
          ? table(
              ['티커', '회사명', typed ? '공시에서 확인한 제품·역할' : '자료일·분류 근거'],
              rows.map((c) => [
                stockLink(c.ticker, c.ticker),
                safe(c.name),
                wrap(
                  c.filtered.length
                    ? c.filtered.map((r) => roleDetails(r, c.relation)).join('')
                    : safe(
                        joined(
                          c.date,
                          {
                            broad: '거래소 업종',
                            deep: '제품·사업 근거',
                            filing_rule: '공시 본문 분류',
                            fdic: 'FDIC 기관 분류',
                          }[c.level],
                        ),
                      ) +
                        ' ' +
                        link(c.source, '분류 근거 ↗'),
                ),
              ]),
            )
          : emptyMarkup('이 조합에 해당하는 회사가 없습니다.'));
    }
    for (const s of target.querySelectorAll('select,input')) s.onchange = draw;
    draw();
  }
  async function loadIndustry() {
    const stamp = version;
    $('#members-download').href = '/api/industries/' + encodeURIComponent(industry) + '/members.csv';
    $('#distribution-download').href =
      '/api/industries/' + encodeURIComponent(industry) + '/distribution.csv';
    $('#industry-name').textContent = '산업 리서치';
    $('#industry-path').textContent = '';
    for (const id of ['industry-children', 'industry-series', 'industry-companies', 'industry-multiples'])
      $('#' + id).innerHTML = hint('자료를 불러오는 중입니다.');
    try {
      const p = await request('/api/industries/' + encodeURIComponent(industry));
      if (version !== stamp) return;
      const title = p.name || industry;
      document.title = title + ' | DRAKOS';
      $('#industry-name').textContent = title;
      $('#industry-path').textContent = Array.isArray(p.path) ? p.path.join(' › ') : p.path || industry;
      $('#industry-children').innerHTML =
        (p.definition?.parent ? '<p>' + industryLink(p.definition.parent, '상위 산업') + '</p>' : '') +
        (p.description ? hint(p.description) : '') +
        (p.children?.length
          ? '<h3>하위 산업</h3><div class="industry-links">' +
            p.children.map((c) => industryLink(c.code, c.name)).join('') +
            '</div>'
          : hint('이 분류가 현재 가장 세부적인 산업입니다.'));
      $('#industry-series').innerHTML = sectorWatch(p.sector_watch)+indicatorList(p.indicators, p.indicator_coverage)+
        (p.market_share_evidence?.length?'<details><summary>구성사의 시장별 점유율 · '+fmt(p.market_share_evidence.length,'건')+'</summary>'+marketShares(p.market_share_evidence)+'</details>':'');
      const members = rowList(p.companies || p.members);
      drawMembers(members);
      $('#industry-multiples').innerHTML =
        (p.method ? hint(p.method) : '') +
        (p.coverage
          ? hint(
              joined(
                '발행사 ' + fmt(p.coverage.issuers, '곳'),
                '수치 확보 ' + fmt(p.coverage.with_metrics, '곳'),
              ),
            )
          : '') +
        distributionTable(p.distribution, p.asof);
    } catch (e) {
      if (stamp === version) {
        $('#industry-children').innerHTML = retry('reload-industry', e.message);
        for (const id of ['industry-series', 'industry-companies', 'industry-multiples'])
          $('#' + id).replaceChildren();
      }
    }
  }
  function businessTable(businesses) {
    const list = rowList(businesses).flatMap((b) => {
      const roles = rowList(b.roles);
      return roles.length
        ? roles.map((r, index) => ({
            ...b,
            ...r,
            weight: index === 0 ? b.weight : null,
            pct: index === 0 ? b.pct : null,
            weight_source: index === 0 ? b.weight_source : null,
          }))
        : [b];
    });
    if (!list.length) return '';
    return (
      '<h3 class="subhead">사업별 시장과 제품</h3>' +
      table(
        ['사업·시장', '분류 · 공정·제품·용도', '매출 비중', '기준일', '근거'],
        list.map((b) => [
          wrap(industryLink(b.code || b.market_code, b.label || b.name || b.business || b.market || '사업')),
          wrap(
            safe(
              joined(
                Array.isArray(b.path) ? b.path.join(' › ') : b.path,
                b.process,
                b.product,
                b.use || b.application,
                b.stage,
                marketScopes[b.scope] || b.scope,
                marketRelations[b.relation] || b.relation,
                b.detail,
              ),
            ),
          ),
          wrap(
            safe(fmt(b.weight ?? b.pct, '%')) +
              ' ' +
              link(b.weight_source, joined(b.weight_period, '비중 공시 ↗')),
          ),
          safe(b.period || b.date || '—'),
          wrap(
            link(b.url || b.source, '원문 ↗') +
              (b.quote ? '<details><summary>근거 문구</summary>' + safe(b.quote) + '</details>' : ''),
          ),
        ]),
      )
    );
  }
  function indicatorList(items, coverage) {
    const list = rowList(items);
    if (!list.length) return emptyMarkup('이 시장에 연결된 외부 지표를 확인할 수 없습니다.');
    const summary = hint(
      '연결된 외부 지표 ' +
        (coverage?.linked ?? list.length) +
        '개 · 관측값 확보 ' +
        (coverage?.observed ?? list.filter((i) => i.latest && Plots.numeric(i.latest.value)).length) +
        '개',
    );
    const render = (i) => {
      const v = i.latest || {},
        context = [i.category, i.kind, i.relation, i.access].filter(Boolean).join(' · ');
      return (
        '<details class="indicator" data-indicator="' +
        safe(i.id) +
        '"><summary><span><strong>' +
        safe(i.name || i.id) +
        '</strong><small>' +
        safe(joined(i.business, context)) +
        '</small></span><span class="indicator-number">' +
        safe(fmt(v.value, i.unit)) +
        '<small>' +
        safe(v.date || i.status || '관측값 미확인') +
        '</small></span></summary><div class="indicator-detail">' +
        (i.mechanism ? '<p>' + safe(i.mechanism) + '</p>' : '') +
        hint(
          joined(
            i.channel,
            i.direction,
            i.lag,
            i.frequency,
            i.basis,
            Plots.numeric(i.companies) ? '연결된 기업 ' + i.companies + '곳' : '',
            v.date ? i.status : '',
            instrument(v),
            i.updated_at ? '수집 ' + i.updated_at : '',
          ),
        ) +
        '<div class="work-actions">' +
        link(v.url || v.source || i.source, i.source_name || '공식 출처 ↗') +
        link(i.business_source, '사업 노출 근거 ↗') +
        '<button class="small-action" data-work="indicator-series" data-id="' +
        safe(i.id) +
        '">관측 이력 보기</button></div></div></details>'
      );
    };
    const groups = new Map();
    for (const i of list.slice(5)) {
      const name = i.category || '연관 지표';
      if (!groups.has(name)) groups.set(name, []);
      groups.get(name).push(i);
    }
    const extra = [...groups.entries()]
      .map(
        ([name, rows]) => '<h3 class="indicator-group">' + safe(name) + '</h3>' + rows.map(render).join(''),
      )
      .join('');
    return (
      summary +
      list.slice(0, 5).map(render).join('') +
      (list.length > 5
        ? '<details class="more-list"><summary>나머지 ' +
          (list.length - 5) +
          '개 지표 보기</summary>' +
          extra +
          '</details>'
        : '')
    );
  }
  function instrument(row) {
    const right = { call: '콜', put: '풋', C: '콜', P: '풋' };
    return joined(
      row.contract,
      row.expiry && '만기 ' + row.expiry,
      row.delivery && '인도월 ' + row.delivery,
      right[row.right] || row.right,
      row.strike !== undefined && row.strike !== null ? '행사가 ' + row.strike : '',
      row.multiplier ? '승수 ' + row.multiplier : '',
      row.currency,
    );
  }
  let seriesView = { id: '', contract: '', page: 0 };
  function downloadObservations() {
    const d = seriesCache.get(seriesView.id);
    if (!d) return;
    const rows = observationRows(d);
    if (!rows.length) return;
    const keys = [...new Set(['date', 'value', 'unit', 'source', ...rows.flatMap(Object.keys)])];
    function cell(value) {
      const s = value == null ? '' : String(value);
      return (
        '"' + (typeof value === 'string' && /^[=+@\-\t\r]/.test(s) ? "'" : '') + s.replace(/"/g, '""') + '"'
      );
    }
    const csv = [
      keys.map(cell).join(','),
      ...rows.map((r) =>
        keys
          .map((k) => cell(r[k] ?? (k === 'unit' ? d.unit : k === 'source' ? r.url || d.source : null)))
          .join(','),
      ),
    ].join('\r\n');
    const objectURL = URL.createObjectURL(new Blob(['\uFEFF', csv], { type: 'text/csv;charset=utf-8' }));
    const a = document.createElement('a');
    a.href = objectURL;
    a.download = String(d.id || seriesView.id).replace(/[^a-zA-Z0-9_.-]/g, '_') + '.csv';
    a.click();
    setTimeout(() => URL.revokeObjectURL(objectURL), 1000);
  }
  function observationRows(d) {
    const all = new Map();
    for (const r of [...rowList(d.observations), ...rowList(d.contracts)])
      all.set(JSON.stringify([r.date, r.contract, r.expiry, r.strike, r.right, r.value]), r);
    return [...all.values()];
  }
  function calendarSpread(info) {
    if (!info || !Plots.numeric(info.value)) return '';
    return (
      '<h3 class="subhead">최근월·차근월 스프레드</h3>' +
      hint('동일 거래일의 최근월 가격에서 차근월 가격을 뺀 값입니다.') +
      table(
        ['거래일', '최근월', '차근월', '최근월 − 차근월'],
        [
          [
            safe(info.date),
            wrap(safe(joined(info.near, fmt(info.near_value, info.unit)))),
            wrap(safe(joined(info.next, fmt(info.next_value, info.unit)))),
            safe(fmt(info.value, info.unit)),
          ],
        ],
      )
    );
  }
  async function openSeries(id, update = false) {
    if (!update) seriesView = { id, contract: '', page: 0 };
    const stamp = version;
    showDialog('외부 지표 관측값', hint('관측값을 불러오는 중입니다.'), 'indicator-' + id);
    try {
      let d = seriesCache.get(id);
      if (!d) {
        d = await request('/api/indicators/' + encodeURIComponent(id));
        if (stamp !== version) return;
        seriesCache.set(id, d);
      }
      if (!$('#dialog').open || dialogMode !== 'indicator-' + id) return;
      const obs = observationRows(d),
        contracts = rowList(d.contracts);
      const dated = obs
        .filter((o) => Plots.date(String(o.date || '').slice(0, 10)) && Plots.numeric(o.value))
        .map((o) => ({ ...o, date: String(o.date).slice(0, 10), value: Number(o.value) }))
        .sort((a, b) => a.date.localeCompare(b.date));
      const instruments = [
        ...new Set(dated.filter((o) => o.contract || o.expiry || o.strike != null).map((o) => instrument(o))),
      ];
      if (instruments.length > 1 && !instruments.includes(seriesView.contract)) {
        const preferred = instrument(d.latest || contracts[0] || dated.at(-1));
        seriesView.contract = instruments.includes(preferred) ? preferred : instruments[0];
      }
      const filtered =
        instruments.length > 1 ? dated.filter((r) => instrument(r) === seriesView.contract) : dated;
      const facts = (instruments.length > 1 ? filtered : obs)
        .slice()
        .sort((a, b) => String(b.date || '').localeCompare(String(a.date || '')));
      const start = seriesView.page * 60,
        end = Math.min(start + 60, facts.length);
      const optionData = obs.some((r) => r.strike != null || r.iv != null || r.underlying);
      const makeTable = (rows) =>
        table(
          [
            '관측일',
            '관측값',
            '가격 기준',
            '계약·만기·조건',
            ...(optionData ? ['기초 자산·가격', '추정 내재변동성'] : []),
            '출처',
          ],
          rows.map((o) => [
            safe(o.date || '—'),
            safe(fmt(o.value ?? o.price ?? o.settlement, d.unit)),
            safe(o.observation_type || o.price_type || o.basis || '—'),
            wrap(safe(instrument(o))),
            ...(optionData
              ? [
                  wrap(
                    safe(
                      joined(
                        o.underlying,
                        Plots.numeric(o.underlying_price) ? fmt(o.underlying_price, d.unit) : '',
                      ),
                    ),
                  ),
                  wrap(safe(joined(fmt(o.iv, '%'), o.iv_basis))),
                ]
              : []),
            link(o.url || o.source || d.source, '원문 ↗'),
          ]),
        );
      const picker =
        instruments.length > 1
          ? '<label class="year-select">계약 선택 <select data-series="contract">' +
            instruments
              .map(
                (k) =>
                  '<option ' +
                  (k === seriesView.contract ? 'selected ' : '') +
                  'value="' +
                  safe(k) +
                  '">' +
                  safe(k) +
                  '</option>',
              )
              .join('') +
            '</select></label>'
          : '';
      showDialog(
        d.name || id,
        hint(joined(d.frequency, d.kind, d.status, d.updated_at ? '수집 ' + d.updated_at : '')) +
          '<div class="work-actions">' +
          link(d.source, d.source_name || '공식 출처 ↗') +
          (obs.length || contracts.length
            ? '<button class="small-action" data-work="download-series">관측 CSV ↓</button>'
            : '') +
          '</div>' +
          picker +
          (filtered.length ? '<div id="external-plot" class="plot"></div>' : '') +
          calendarSpread(d.calendar_spread) +
          (contracts.length
            ? '<details class="more-list"><summary>계약별 결제·옵션 가격 ' +
              contracts.length +
              '건</summary>' +
              makeTable(contracts) +
              '</details>'
            : '') +
          (facts.length
            ? '<details class="more-list" ' +
              (seriesView.page ? 'open' : '') +
              '><summary>관측 자료 ' +
              facts.length +
              '건</summary>' +
              makeTable(facts.slice(start, end)) +
              (facts.length > 60
                ? '<div class="work-actions"><button class="small-action" data-work="series-prev" ' +
                  (start ? '' : 'disabled') +
                  '>이전</button><span>' +
                  (start + 1) +
                  '–' +
                  end +
                  ' / ' +
                  facts.length +
                  '</span><button class="small-action" data-work="series-next" ' +
                  (end < facts.length ? '' : 'disabled') +
                  '>다음</button></div>'
                : '') +
              '</details>'
            : !contracts.length
              ? emptyMarkup(d.status || '공개된 관측 시계열이 없습니다.')
              : ''),
        'indicator-' + id,
      );
      if ($('#external-plot'))
        Plots.series($('#external-plot'), filtered, {
          label: d.name,
          format: (v) => fmt(v, d.unit),
          price: false,
          zero: false,
          quarterPrices: [],
          emptyMessage: '수치 관측값이 없습니다.',
          maxGapDays: gapDays(d.frequency),
          markers: filtered.length <= 120,
        });
    } catch (e) {
      if (stamp === version && dialogMode === 'indicator-' + id)
        showDialog('외부 지표 관측값', emptyMarkup(e.message), 'indicator-' + id);
    }
  }
  function gapDays(frequency = '') {
    if (/일|daily/i.test(frequency)) return 12;
    if (/주|weekly/i.test(frequency)) return 21;
    if (/월|month/i.test(frequency)) return 65;
    if (/분기|quarter/i.test(frequency)) return 145;
    return 400;
  }
  function filingReview(review = {}) {
    if (!review) return emptyMarkup('공시 검토 대기');
    const categories = {
      business: '사업 구조',
      kpi: '핵심 KPI',
      risk: '리스크',
      accounting: '회계·주석',
      shareholder_return: '자본 배분·환원',
      event: '후속 중요 공시',
    };
    const phases = {
      pending: '검토 대기',
      indexed: '공시 목록 확보',
      partial: '본문 일부 검토',
      reviewed: '대상 공시 본문 검토',
      error: '조회 오류',
    };
    const coverage = review.coverage;
    let html = hint(
      joined(
        phases[review.status] || review.status,
        typeof coverage === 'string'
          ? coverage
          : coverage
            ? '대상 ' +
              fmt(coverage.indexed, '건') +
              ' · 본문 검토 ' +
              fmt(coverage.reviewed, '건') +
              ' · 연간 보고서 ' +
              fmt(coverage.annual, '건')
            : '',
        coverage?.method,
      ),
    );
    const items = rowList(review.items);
    for (const key of new Set(items.map((i) => i.category))) {
      const rows = items.filter((i) => i.category === key);
      html +=
        '<h3 class="subhead">' +
        safe(categories[key] || key) +
        '</h3>' +
        rows
          .map(
            (i) =>
              '<details class="work-entry"><summary>' +
              safe(i.label || key) +
              '</summary><p>' +
              safe(i.value ?? '') +
              '</p>' +
              (i.quote ? '<blockquote>' + safe(i.quote) + '</blockquote>' : '') +
              hint(
                joined(
                  i.form,
                  i.section,
                  i.period ? '회계 기간 ' + i.period : '',
                  i.filed ? '공시 ' + i.filed : '',
                ),
              ) +
              link(i.url, '공시 원문 ↗') +
              '</details>',
          )
          .join('');
    }
    if (!items.length) html += emptyMarkup('아직 근거가 연결된 검토 항목이 없습니다.');
    const filings = rowList(review.filings);
    if (filings.length)
      html +=
        '<details class="more-list"><summary>검토 대상 공시 ' +
        filings.length +
        '건</summary>' +
        table(
          ['종류', '회계 기간', '공시일', '검토 상태', '공시'],
          filings.map((f) => [
            safe(f.form),
            safe(f.period),
            safe(f.filed),
            safe(phases[f.status] || f.status || '—'),
            link(f.url, '원문 ↗'),
          ]),
        ) +
        '</details>';
    return html;
  }
  const multipleNames = {
    hpc_lease_musd: 'HPC 임대 매출',
    hpc_base_rent_musd: 'HPC 기본 임대료',
    hpc_energized_mw: '전력 공급을 시작한 IT 용량',
    hpc_billable_mw: '과금 가능 고객 전력용량',
    colo_revenue_musd: '코로케이션 매출',
    cloud_services_musd: '클라우드 서비스 매출',
    cloud_arr_musd: '기말 연환산 매출',
    cloud_backlog_musd: '공시 수주잔고',
    per: 'PER',
    pbr: 'PBR',
    psr: 'PSR',
    roic: 'ROIC',
    operating_margin: '영업이익률',
    annual_operating_margin: '연간 영업이익률',
    annual_revenue_growth: '연 매출 성장률',
    ev_ebitda: 'EV/EBITDA',
    p_ffo: 'P/FFO',
    p_nav: 'P/NAV',
    net_interest_margin: '순이자마진',
    net_interest_margin_fte: '세금등가 기준 순이자마진',
    net_interest_margin_fdic: '은행법인 순이자마진 · 연초 이후 연율',
    regulated_roa: '은행법인 ROA · 연초 이후 연율',
    regulated_roe: '은행법인 ROE · 연초 이후 연율',
    deposit_assets: '은행법인 분기 말 예금/총자산',
    redeemable_common_musd: '환매 대상 보통주 장부액',
    redemption_per_share: '공시 주당 환매가',
    spac_price_to_redemption: '종가/공시 환매가',
    occupancy: '가동률·점유율',
    ffo_per_share: '주당 FFO',
    tce: '정기용선환산 운임',
    backlog: '수주잔고',
  };
  function multipleVal(v, key, unit = '') {
    return fmt(
      v,
      unit ||
        {
          redeemable_common_musd: '백만 USD',
          redemption_per_share: 'USD/주',
          spac_price_to_redemption: '배',
        }[key] ||
        (['per', 'pbr', 'psr', 'ev_ebitda', 'p_ffo', 'p_nav'].includes(key)
          ? '배'
          : [
                'roic',
                'operating_margin',
                'annual_operating_margin',
                'annual_revenue_growth',
                'dividend_yield',
                'net_interest_margin',
                'net_interest_margin_fte',
                'net_interest_margin_fdic',
                'regulated_roa',
                'regulated_roe',
                'deposit_assets',
                'occupancy',
              ].includes(key)
            ? '%'
            : ''),
    );
  }
  function distributionTable(rows, asof) {
    const list = rowList(rows);
    if (!list.length) return emptyMarkup('동일 기준일로 비교할 수 있는 표본이 없습니다.');
    const withIssuer = list.some((d) => d.issuer_value != null || d.premium_pct != null || d.gap_pp != null);
    return (
      (asof ? hint('비교 기준일 ' + asof) : '') +
      table(
        [
          '지표',
          '표본 수',
          '25백분위',
          '중앙값',
          '75백분위',
          ...(withIssuer ? ['해당 기업', '중앙값 대비'] : []),
          '포함 종목·자료일',
        ],
        list.map((d) => [
          safe(multipleNames[d.metric] || d.metric),
          safe(fmt(d.n) + (d.low_sample ? ' · 소표본' : '')),
          safe(multipleVal(d.p25, d.metric, d.unit)),
          safe(multipleVal(d.median, d.metric, d.unit)),
          safe(multipleVal(d.p75, d.metric, d.unit)),
          ...(withIssuer
            ? [
                safe(multipleVal(d.issuer_value, d.metric, d.unit)),
                safe(Plots.numeric(d.gap_pp) ? fmt(d.gap_pp, '%p') : fmt(d.premium_pct, '%')),
              ]
            : []),
          wrap(
            safe(
              joined(rowList(d.tickers).join(', '), d.asof_min, d.asof_max !== d.asof_min ? d.asof_max : ''),
            ),
          ),
        ]),
      )
    );
  }
  function peerComparison(p = {}) {
    if (!p) return emptyMarkup('비교기업 검토 대기');
    const rows = rowList(p.rows);
    let html = hint(joined(p.asof, p.scope, p.method));
    if (!rows.length) return html + emptyMarkup('공시와 기준일이 확인된 비교기업이 없습니다.');
    const keys = Array.from(
      new Set([
        'per',
        'pbr',
        'psr',
        'roic',
        'operating_margin',
        ...rows.flatMap((r) => Object.keys(r.metrics || {})),
      ]),
    );
    const roles = { direct: '직접 경쟁', auxiliary: '인접 비교' },
      relations = {
        issuer_named: '발행사 명시',
        product_overlap: '제품 중복',
        screened_product_overlap: '양사 공시의 제품 일치',
        same_business_role: '동일 세부 제품·서비스',
        adjacent_business_role: '인접 제품·서비스',
        fdic_loan_mix: '은행 대출 구성 비교',
        spac_redemption: '환매 대상 보통주 규모 비교',
      };
    const paired = rows.filter((r) => ['same_business_role', 'adjacent_business_role'].includes(r.relation));
    if (paired.length)
      html += hint(
        '공시 역할 대조 · 동일 제품·서비스 ' +
          paired.filter((r) => r.relation === 'same_business_role').length +
          '곳 · 인접 제품·서비스 ' +
          paired.filter((r) => r.relation === 'adjacent_business_role').length +
          '곳',
      );
    html += table(
      ['경쟁사', '시장·관계', ...keys.map((k) => multipleNames[k] || k), '자료일', '근거·한계'],
      rows.map((r) => [
        wrap(r.local === true ? stockLink(r.ticker, joined(r.name, r.ticker)) : safe(joined(r.name, r.ticker))),
        wrap(
          (r.code && r.market ? industryLink(r.code, r.market) : safe(r.market || '')) +
            '<small class="datum-date">' +
            safe(joined(roles[r.role] || r.role, relations[r.relation] || r.relation)) +
            '</small>',
        ),
        ...keys.map((k) => {
          const val = r.metrics?.[k],
            formatted = multipleVal(
              typeof val === 'object' && val ? val.value : val,
              k,
              val?.unit || r.metric_units?.[k],
            );
          const source = r.metric_sources?.[k];
          return (
            safe(formatted) +
            (r.metric_dates?.[k] ? '<small class="datum-date">' + (['per', 'pbr', 'psr'].includes(k) ? '종가 ' : '') + safe(r.metric_dates[k]) + '</small>' : '') +
            (r.metric_fundamentals_dates?.[k]
              ? '<small class="datum-date">재무 ' + safe(r.metric_fundamentals_dates[k]) + '</small>'
              : '') +
            (r.metric_notes?.[k] ? '<small class="datum-date">' + safe(r.metric_notes[k]) + '</small>' : '') +
            (source ? link(source, '원문 ↗') : '')
          );
        }),
        safe(r.date || '—'),
        wrap(
          safe(
            joined(
              r.issuer_stage && '해당 기업 · ' + r.issuer_stage,
              r.other_stage && '비교 기업 · ' + r.other_stage,
              r.reason,
              r.similarity_limit,
              r.include_in_distribution === false
                ? r.include_in_screened_distribution
                  ? '후보군 분포에만 포함'
                  : '주력 비교군 분포에서 제외'
                : '',
            ),
          ) +
            ' ' +
            link(r.url || r.source, '비교 근거 ↗') +
            ' ' +
            link(r.other_url, '상대 회사 근거 ↗') +
            (r.evidence || r.other_quote
              ? '<details><summary>근거 문구</summary>' +
                (r.evidence
                  ? '<p>' + safe(r.other_quote ? '해당 기업 · ' : '') + safe(r.evidence) + '</p>'
                  : '') +
                (r.other_quote ? '<p>비교 기업 · ' + safe(r.other_quote) + '</p>' : '') +
                '</details>'
              : ''),
        ),
      ]),
    );
    return (
      html +
      '<h3 class="subhead">비교기업 배수 분포</h3>' +
      distributionTable(p.distribution, p.asof) +
      (p.screened_distribution?.length
        ? '<details class="more-list"><summary>사업 구성으로 선별한 비교 후보군의 분포</summary>' +
          distributionTable(p.screened_distribution, p.asof) +
          '</details>'
        : '')
    );
  }
  // Additional time series and source availability use the same read-only dataset displayed above.
  function shareholder(value) {
    returns = value || null;
    renderReturns();
  }
  const returnMetrics = {
    dps: ['주당배당금', '분기별 배당락일을 기준으로 합산한 주식분할 조정 주당배당금입니다.', 'share'],
    dividends_paid: ['보통주 현금배당', '해당 분기에 보통주 주주에게 실제 지급한 배당금입니다.', 'cash'],
    company_dividends_paid: ['회사 전체 현금배당', '보통주·우선주 등 회사 전체 배당 지급액입니다.', 'cash'],
    repurchases: ['자사주 매입', '해당 분기의 보통주 매입 지급액입니다.', 'cash'],
    equity_issuance: ['보통주 발행', '해당 분기의 보통주 발행 현금 유입액입니다.', 'cash'],
    dividend_yield: ['배당수익률', '분기 말 직전 1년 주당배당금 ÷ 분기 말 종가 × 100', 'rate'],
    net_payout_yield: [
      '순주주환원율',
      '당시 공개된 최근 1년 보통주 배당과 자사주 매입에서 신주 발행을 뺀 금액 ÷ 분기 말 시가총액 × 100',
      'rate',
    ],
    gross_payout_ratio: [
      '총주주환원성향',
      '당시 공개된 최근 1년 보통주 배당과 자사주 매입 합계 ÷ 보통주 귀속 순이익 × 100',
      'rate',
    ],
  };
  function workTabs(action, items, selected) {
    return (
      '<div class="work-tabs">' +
      Object.entries(items)
        .map(
          ([id, label]) =>
            '<button type="button" data-work="' +
            action +
            '" data-id="' +
            safe(id) +
            '" aria-pressed="' +
            (id === selected) +
            '">' +
            safe(label) +
            '</button>',
        )
        .join('') +
      '</div>'
    );
  }
  function renderReturns() {
    if (!symbol) return;
    const box = $('#shareholder-content'),
      rows = rowList(returns?.quarterly)
        .filter((r) => Plots.date(r.date))
        .sort((a, b) => a.date.localeCompare(b.date)),
      events = rowList(returns?.events);
    const [name, definition, type] = returnMetrics[returnMetric],
      format = (v, r) => fmt(v, type === 'share' ? 'USD/주' : type === 'rate' ? '%' : r?.currency || '');
    const full = rows.map((r) => ({
        ...r,
        value: Plots.numeric(r[returnMetric]) ? Number(r[returnMetric]) : null,
      })),
      latest = full.at(-1);
    let html = '';
    if (full.length) {
      html +=
        workTabs(
          'return-metric',
          Object.fromEntries(Object.entries(returnMetrics).map(([k, v]) => [k, v[0]])),
          returnMetric,
        ) +
        '<div class="plot-head"><div><div class="metric-title">' +
        safe(name) +
        '</div><div class="metric-value">' +
        safe(format(latest.value, latest)) +
        '</div><div class="metric-date">' +
        safe(joined(latest.date, latest.metric_status?.[returnMetric])) +
        '</div></div></div><div id="return-plot" class="plot"></div>' +
        hint(definition) +
        '<details class="more-list"><summary>분기별 수치와 근거</summary>' +
        table(
          ['분기 말', name, '종가일', '재무 기준일', '근거·미산출 사유'],
          full
            .slice()
            .reverse()
            .map((r) => {
              const market = ['dps', 'dividend_yield'].includes(returnMetric),
                trailing = ['net_payout_yield', 'gross_payout_ratio'].includes(returnMetric);
              return [
                safe(r.date),
                safe(format(r.value, r)),
                safe(type === 'rate' ? r.price_date || '—' : '—'),
                safe(trailing ? r.payout_fundamentals_date || '—' : r.date),
                wrap(
                  safe(r.metric_status?.[returnMetric] || '') +
                    ' ' +
                    link(
                      market ? returns.event_source : trailing ? r.ttm_source : r.source,
                      market
                        ? '배당락일 이력 ↗'
                        : joined('공시', trailing ? r.ttm_filed : r.period_filed, '↗'),
                    ),
                ),
              ];
            }),
        ) +
        '</details>';
    } else html += emptyMarkup(returns?.status || '보관된 분기별 주주환원 공시가 없습니다.');
    if (events.length)
      html +=
        '<details class="more-list"><summary>배당락일별 내역 ' +
        events.length +
        '건</summary>' +
        table(
          ['배당락일', '주당 배당', '구분', '출처'],
          events
            .slice()
            .sort((a, b) => b.date.localeCompare(a.date))
            .map((e) => [
              safe(e.date),
              safe(fmt(e.amount, e.currency)),
              safe(e.type || '—'),
              link(e.source, '원문 ↗'),
            ]),
        ) +
        '</details>';
    if (returns?.coverage_from || returns?.coverage_through)
      html += hint('배당락일 이력 범위 ' + joined(returns.coverage_from, returns.coverage_through));
    box.innerHTML = html;
    if (full.length)
      Plots.series(
        $('#return-plot'),
        type === 'cash'
          ? full.map((r) => (r.currency === latest.currency ? r : { ...r, value: null }))
          : full,
        {
          label: name,
          format,
          quarterPrices: [],
          zero: true,
          emptyMessage:
            latest.metric_status?.[returnMetric] || '이 기간에 공시·가격으로 산출한 값이 없습니다.',
        },
      );
  }
  const forecastMetrics = {
    revenue: '매출',
    operating_income: '영업이익 (EBIT)',
    net_income: '순이익',
    forward_per: '선행 PER',
    forward_pbr: '선행 PBR',
    forward_psr: '선행 PSR',
    forward_per_adjusted: '제공처 EPS 선행 PER',
  };
  const guidanceNames = {
    ...forecastMetrics,
    operating_margin: '영업이익률',
    gross_margin: '매출총이익률',
    eps: '주당순이익',
    revenue_growth: '매출 성장률',
    capex: '설비투자',
  };
  const frequencies = { year: '연간', quarter: '분기' };
  async function loadForecast(force = false, refresh = false) {
    if (!symbol || (forecast && !force) || forecastLoading) return;
    clearTimeout(forecastTimer);
    const stamp = version;
    forecastLoading = true;
    const startingPriceRevision = priceRevision;
    try {
      const data = await request(api('/forecast') + (refresh ? '?refresh=true' : ''));
      if (stamp === version) {
        forecast = data;
        renderForecast();
        if (forecast.guidance_history && $('#guidance-history')) $('#guidance-history').innerHTML=guidanceHistory(forecast.guidance_history);
        if (
          ['pending', 'queued', 'loading', 'running', 'collecting'].includes(data.collection?.state)
        )
          forecastTimer = setTimeout(() => loadForecast(true), 5500);
        else if (data.collection?.retry_at) {
          const delay = Date.parse(data.collection.retry_at) - Date.now();
          if (Number.isFinite(delay))
            forecastTimer = setTimeout(() => loadForecast(true), Math.min(2147483647, Math.max(60000, delay + 5000)));
        }
      }
    } catch (error) {
      if (stamp === version) $('#forecast-content').innerHTML = retry('reload-forecast', error.message);
    } finally {
      if (stamp === version) {
        forecastLoading = false;
        if (forecast && priceRevision !== startingPriceRevision) loadForecast(true);
      }
    }
  }
  function pricesChanged(previous, current) {
    const status = $('#forecast-price-progress');
    if (status) status.textContent = '선행 배수 계산용 종가 · ' + priceProgress(current || {});
    const q = current?.quote,
      old = previous?.quote;
    if (!q?.date || !Plots.numeric(q.price)) return;
    if (
      q.date === old?.date &&
      q.price === old?.price &&
      !(previous?.pending_companions?.length && !current.pending_companions?.length)
    )
      return;
    if (
      !previous &&
      ((forecast?.market?.price_date === q.date.slice(0, 10) && forecast?.market?.price === q.price) ||
        (!forecastLoading && !forecast))
    )
      return;
    priceRevision++;
    if (forecast && !forecastLoading) loadForecast(true);
  }
  const normalizeFrequency = (v) =>
    ({ annual: 'year', year: 'year', yearly: 'year', quarter: 'quarter', quarterly: 'quarter' })[v];
  function forecastRows(group) {
    const annual = rowList(forecast[group]);
    const separate = rowList(forecast['quarterly_' + group]).filter(
      (r) => !r.frequency || normalizeFrequency(r.frequency) === 'quarter',
    );
    return forecastFrequency === 'quarter'
      ? [...separate, ...annual.filter((r) => normalizeFrequency(r.frequency) === 'quarter')]
      : annual.filter((r) => !r.frequency || normalizeFrequency(r.frequency) === 'year');
  }
  function periodIdentity(row) {
    const raw = String(row.period || row.fiscal_period || ''),
      year = Number(row.fiscal_year || row.year || raw.match(/20\d{2}/)?.[0] || 0);
    if (forecastFrequency === 'year') {
      return year > 1900 ? { key: year, label: row.period_label || 'FY ' + year } : null;
    }
    const quarter = Number(
      String(
        row.fiscal_quarter || row.quarter || raw.match(/Q([1-4])/i)?.[1] || raw.match(/([1-4])Q/i)?.[1] || '',
      ).match(/[1-4]/)?.[0] || 0,
    );
    const endDate = row.period_end || row.date,
      label = year > 1900 && quarter ? 'FY ' + year + ' Q' + quarter : '';
    if (Plots.date(endDate))
      return {
        key: Date.parse(endDate) / 86400000,
        label:
          row.period_label ||
          label ||
          (row.period_precision === 'month' ? endDate.slice(0, 7) + ' 종료 분기' : endDate),
      };
    const known = [...forecastRows('actuals'), ...forecastRows('consensus')].find(
      (v) =>
        Number(v.fiscal_year || v.year) === year &&
        Number(String(v.quarter || v.fiscal_quarter || '').match(/[1-4]/)?.[0]) === quarter &&
        Plots.date(v.period_end || v.date),
    );
    if (known)
      return { key: Date.parse(known.period_end || known.date) / 86400000, label: row.period_label || label };
    return label ? { key: year * 4 + quarter, label: row.period_label || label, ordinal: true } : null;
  }
  function periodCaption(row) {
    if (!row.period_end || row.period_precision === 'year') return '';
    const date = row.period_precision === 'month' ? row.period_end.slice(0, 7) : row.period_end;
    return row._period.label.includes(date) ? '' : '<small class="datum-date">' + safe(date) + '</small>';
  }
  function revenueComparison(row, metric) {
    if (forecastFrequency !== 'year' || !['revenue', 'forward_psr'].includes(metric)) return null;
    if (metric === 'forward_psr' && /^제공사가 발표/.test(row.metric_basis?.forward_psr || '')) return null;
    const comparison = row.metric_comparisons?.revenue;
    return comparison?.observations?.length ? comparison : null;
  }
  function comparisonSummary(check) {
    const labels = {
      different_period: '제공처가 집계한 결산 기간이 다릅니다.',
      different_currency: '제공처의 원표시 통화가 다릅니다.',
      divergent: '같은 통화로 집계한 예상 매출에 차이가 있습니다.',
      unit_unverified: '제공처의 통화 또는 단위를 확인하는 중입니다.',
    };
    return joined(
      check.reason || labels[check.status] || '제공처의 예상 매출 대조',
      check.status === 'divergent' && Plots.numeric(check.difference_pct)
        ? '최저값 대비 차이 ' + fmt(check.difference_pct, '%')
        : '',
      check.selection === 'withheld' ? '매출 채택 보류' : '표시값은 선택한 제공처의 추정치',
    );
  }
  function comparisonMarkup(row, metric) {
    const check = revenueComparison(row, metric);
    if (!check) return '';
    return (
      '<div class="provider-check"><strong>제공처별 예상 매출</strong><p>' +
      safe(comparisonSummary(check)) +
      '</p><ul>' +
      check.observations
        .map((o) => {
          const choice = check.selection === 'withheld' ? '보류' : o.selected ? '표시값' : '대조값';
          const details = joined(
            o.asof && (/조회|수집|collect|retriev/.test(o.asof_kind || '') ? '조회일 ' : '자료일 ') + o.asof,
            o.period_end &&
              '대상 결산 ' + (o.period_precision === 'month' ? o.period_end.slice(0, 7) : o.period_end),
            Plots.numeric(o.analysts) ? fmt(o.analysts, '명') : '',
            o.currency_basis,
          );
          return (
            '<li><span>' +
            safe(joined(choice, o.provider, fmt(o.value, o.currency || '통화 미확인'))) +
            '</span><small>' +
            safe(details) +
            ' ' +
            link(o.source, '추정 원문 ↗') +
            (o.evidence_source ? ' ' + link(o.evidence_source, '대조 근거 ↗') : '') +
            '</small></li>'
          );
        })
        .join('') +
      '</ul></div>'
    );
  }
  function metricUnit(row) {
    return forecastMetric.startsWith('forward_') ? '배' : row.currency || forecast.currency || '';
  }
  function metricSource(row, metric = forecastMetric) {
    const s = row.metric_sources?.[metric] || row.sources?.[metric];
    return typeof s === 'string' ? s : s?.url || s?.source || row.source || row.url || '';
  }
  function estimateLink(row, metric) {
    const comparison = revenueComparison(row, metric);
    if (metric === 'revenue' && comparison) {
      if (comparison.selection === 'withheld') return '';
      const primary = comparison.observations.find((o) => o.selected);
      if (primary?.source) return link(primary.source, (primary.provider || '표시값 원문') + ' ↗');
    }
    return link(metricSource(row, metric), row.provider ? row.provider + ' ↗' : '추정치 출처 ↗');
  }
  function metadataScalar(value, key) {
    return value && typeof value === 'object' && !Array.isArray(value) ? value[key] : value;
  }
  function estimateInfo(row) {
    const meta = row.metric_sources?.[forecastMetric] || {},
      key = forecastMetric;
    const detail = row.metric_details?.[key] || {};
    const asof =
      row.metric_dates?.[key] ||
      metadataScalar(row.metric_asof, key) ||
      meta.asof ||
      detail.asof ||
      row.asof ||
      row.as_of ||
      row.observed_at ||
      row.retrieved_at ||
      '';
    const n =
      metadataScalar(row.metric_counts ?? row.analyst_counts ?? row.analyst_count ?? row.analysts, key) ??
      detail.analysts ??
      meta.analyst_count;
    const range = row.ranges?.[key] || row.metric_ranges?.[key] || {};
    const fx = row.chart_fx;
    const notes = [
      asof
        ? (/collect|retriev|capture|조회|수집|observ/i.test(row.asof_kind || '') ? '조회일 ' : '자료 기준 ') +
          asof
        : '',
      Plots.numeric(n) ? '애널리스트 ' + fmt(n, '명') : '',
      row.period_basis,
      row.price_date && key.startsWith('forward_') && !/^제공사가 발표/.test(row.metric_basis?.[key] || '')
        ? '주가 ' + row.price_date
        : '',
      key === 'forward_psr' && Plots.numeric(row.market_cap)
        ? '시가총액 ' + fmt(row.market_cap, 'USD') + ' · ' + (forecast.market?.market_cap_basis || '')
        : '',
      fx && !key.startsWith('forward_') && Plots.numeric(row.chart_values?.[key])
        ? '차트 ' +
          fmt(row.chart_values[key], row.chart_currency) +
          ' · 환율 ' +
          fx.from +
          '/' +
          fx.to +
          ' ' +
          fmt(fx.rate) +
          ' (' +
          fx.date +
          ')'
        : '',
      row.metric_status?.[key] || '',
      row.metric_basis?.[key] || detail.basis || meta.basis || '',
    ].filter(Boolean);
    if (Plots.numeric(range.low) || Plots.numeric(range.high))
      notes.push('추정 범위 ' + fmt(range.low, metricUnit(row)) + ' – ' + fmt(range.high, metricUnit(row)));
    return joined(...notes);
  }
  function earningsBasis(row, key) {
    if (!['forward_per', 'forward_per_adjusted'].includes(key) || !Plots.numeric(row[key])) return '';
    const basis = String(row.metric_basis?.[key] || '');
    const namedGaap = /\bGAAP\b|IFRS|eps_gaap/i.test(basis),
      adjusted = /non[- ]?gaap|adjusted|조정/i.test(basis);
    if (adjusted && !/가능|미공개|여부|불명|unknown/i.test(basis)) return '조정 EPS 기준';
    if (namedGaap && !adjusted) return /IFRS/i.test(basis) ? 'IFRS EPS 기준' : 'GAAP EPS 기준';
    return /^제공사가 발표/.test(basis)
      ? '제공처 게시 PER · EPS 조정 여부 미공개'
      : '제공처 EPS · 조정 여부 미공개';
  }
  function officialRows() {
    return rowList(forecast.guidance).filter((r) => normalizeFrequency(r.frequency) === forecastFrequency);
  }
  function comparableGuidance(row) {
    if (row.metric !== forecastMetric || (row.scope && row.scope !== 'company')) return false;
    return (
      row.unit === 'currency' &&
      row.currency === forecast.currency &&
      (row.basis === 'GAAP' || row.basis === 'IFRS' || (row.metric === 'revenue' && row.basis === 'company'))
    );
  }
  function guideTable(rows = officialRows()) {
    if (!rows.length) return emptyMarkup('해당 기간에 원문으로 확인한 회사 공식 가이던스가 없습니다.');
    function format(value, r) {
      return fmt(
        value,
        r.unit === 'percent'
          ? '%'
          : r.unit === 'currency_per_share'
            ? (r.currency || '') + '/주'
            : r.unit === 'currency'
              ? r.currency
              : r.unit,
      );
    }
    return table(
      ['대상 기간', '항목', '공식 범위·목표', '회계 기준·범위', '기준 주가의 선행 배수', '발표일', '출처'],
      rows.map((r) => [
        safe(r.period || periodIdentity(r)?.label || '—'),
        safe(guidanceNames[r.metric] || r.metric),
        safe(
          [r.low ?? r.target, r.high]
            .filter(Plots.numeric)
            .map((v) => format(v, r))
            .join(' – ') || '—',
        ),
        wrap(
          safe(
            joined(
              r.basis,
              r.scope === 'company' ? '회사 전체' : r.scope,
              r.is_forward === false ? '실적 발표 전 과거 전망' : '',
            ),
          ),
        ),
        r.valuation
          ? wrap(
              safe(
                joined(
                  forecastMetrics[r.valuation.metric] || r.valuation.metric,
                  [r.valuation.low, r.valuation.high]
                    .filter(Plots.numeric)
                    .map((v) => fmt(v, '배'))
                    .join(' – '),
                  r.valuation.price_date,
                ),
              ),
            )
          : '—',
        safe(r.announced || '—'),
        link(r.source, '발표 원문 ↗'),
      ]),
    );
  }
  function consensusChart(actual, estimates, guidance) {
    const k = forecastMetric,
      projected = estimates.filter((r) => Plots.numeric(r[k])),
      reported = actual.filter((r) => Plots.numeric(r[k]));
    const official = guidance.filter((r) => [r.low, r.high, r.target].some(Plots.numeric));
    const plotted = [...reported, ...projected, ...official];
    if (!plotted.length)
      return emptyMarkup(
        estimates.find((r) => r.metric_status?.[k])?.metric_status[k] ||
          '이 지표의 확인된 실적·애널리스트 평균이 없습니다.',
      );
    const times = [...new Map(plotted.map((r) => [r._period.key, r._period])).values()].sort(
      (a, b) => a.key - b.key,
    );
    const width = Math.max(270, $('#forecast-content').clientWidth || 750),
      height = 232,
      left = 52,
      right = width - 22,
      top = 14,
      bottom = height - 30;
    const vs = [...reported, ...projected]
      .map((r) => Number(r[k]))
      .concat(official.flatMap((r) => [r.low, r.high, r.target].filter(Plots.numeric).map(Number)));
    const min = Math.min(0, ...vs),
      spread = (Math.max(0, ...vs) - min || 1) * 1.08;
    const x = (when) =>
      times.length === 1
        ? (left + right) / 2
        : left + ((when - times[0].key) / (times.at(-1).key - times[0].key)) * (right - left);
    const y = (v) => bottom - ((Number(v) - min) / spread) * (bottom - top);
    const size = width < 480 ? 3 : 7,
      labels = new Set(
        Array.from({ length: Math.min(times.length, size) }, (_, i) =>
          Math.round((i * (times.length - 1)) / Math.max(1, Math.min(times.length, size) - 1)),
        ),
      );
    let svg =
      '<svg class="forecast-plot" role="img" aria-label="' +
      safe(forecastMetrics[k]) +
      ' ' +
      frequencies[forecastFrequency] +
      ' 실적 및 애널리스트 컨센서스" viewBox="0 0 ' +
      width +
      ' ' +
      height +
      '">';
    for (let i = 0; i <= 4; i++) {
      const v = min + (spread * i) / 4,
        yy = y(v);
      svg +=
        '<line x1="' +
        left +
        '" x2="' +
        right +
        '" y1="' +
        yy +
        '" y2="' +
        yy +
        '" stroke="#e2e6e0"/><text font-size="11" fill="#535b53" x="' +
        (left - 6) +
        '" y="' +
        (yy + 3) +
        '" text-anchor="end">' +
        safe(Plots.compact(v, 1)) +
        '</text>';
    }
    times.forEach((t, i) => {
      if (labels.has(i))
        svg +=
          '<text font-size="11" fill="#535b53" x="' +
          x(t.key) +
          '" y="' +
          (bottom + 20) +
          '" text-anchor="middle">' +
          safe(t.label.replace('FY ', '').replace(' 종료 분기', '').replace('년 연간', '')) +
          '</text>';
    });
    for (const r of official) {
      const lo = r.low ?? r.target ?? r.high,
        hi = r.high ?? r.target ?? r.low;
      svg +=
        '<rect data-guidance="official" x="' +
        (x(r._period.key) - 5) +
        '" width="10" y="' +
        Math.min(y(hi), y(lo)) +
        '" height="' +
        Math.max(2, Math.abs(y(lo) - y(hi))) +
        '" fill="#d7dfd4" stroke="#5a6958"><title>' +
        safe(joined(r._period.label, '회사 가이던스', fmt(lo, metricUnit(r)), fmt(hi, metricUnit(r)))) +
        '</title></rect>';
    }
    for (const [type, rows] of [
      ['actual', actual],
      ['consensus', estimates],
    ]) {
      if (!rows.some((r) => Plots.numeric(r[k]))) continue;
      let prev = null,
        priorBasis = '';
      const maxGap = rows[0]._period.key > 12000 ? 140 : 1;
      const path = rows
        .map((r) => {
          if (!Plots.numeric(r[k])) {
            prev = null;
            return '';
          }
          const t = r._period.key,
            basis = joined(r.currency, r.metric_basis?.[k], type === 'consensus' ? r.provider : ''),
            join = prev !== null && t > prev && t - prev <= maxGap && basis === priorBasis;
          prev = t;
          priorBasis = basis;
          return (join ? 'L' : 'M') + x(t) + ' ' + y(r[k]);
        })
        .join(' ');
      svg +=
        '<path data-track="' +
        type +
        '" d="' +
        path +
        '" fill="none" stroke="#303730" stroke-width="2.2" ' +
        (type === 'consensus' ? 'stroke-dasharray="5 4"' : '') +
        '/>';
      for (const r of rows.filter((v) => Plots.numeric(v[k])))
        svg +=
          '<circle data-point="' +
          type +
          '" cx="' +
          x(r._period.key) +
          '" cy="' +
          y(r[k]) +
          '" r="3" stroke="#333b33" fill="' +
          (type === 'actual' ? '#333b33' : 'white') +
          '"><title>' +
          safe(
            joined(
              r._period.label,
              type === 'actual' ? (k.startsWith('forward_') ? '과거 배수' : '공시 실적') : '애널리스트 전망',
              fmt(r[k], metricUnit(r)),
              type === 'consensus' ? earningsBasis(r, k) : '',
              type === 'consensus' && revenueComparison(r, k)
                ? comparisonSummary(revenueComparison(r, k))
                : '',
            ),
          ) +
          '</title></circle>';
    }
    return (
      svg +
      '</svg><div class="consensus-key">' +
      (reported.length
        ? '<span><b></b>' + (k.startsWith('forward_') ? '과거 배수' : '공시 실적') + '</span>'
        : '') +
      (projected.length ? '<span class="estimate"><b></b>애널리스트 컨센서스</span>' : '') +
      (official.length ? '<span class="guidance"><b></b>회사 공식 가이던스</span>' : '') +
      '</div>'
    );
  }
  function renderForecast() {
    const ordered = (rows) =>
      rows
        .map((r) => ({ ...r, _period: periodIdentity(r) }))
        .filter((r) => r._period)
        .sort((a, b) => a._period.key - b._period.key);
    const k = forecastMetric,
      historicalKey = { forward_per: 'per', forward_pbr: 'pbr', forward_psr: 'psr' }[k] || k;
    const actual = ordered(forecastRows('actuals')).map((r) => ({ ...r, [k]: r[historicalKey] })),
      estimates = ordered(forecastRows('consensus')).map((r) =>
        revenueComparison(r, k)?.selection === 'withheld'
          ? { ...r, [k]: null, chart_values: { ...r.chart_values, [k]: null } }
          : r,
      );
    const valuationKey = (r) =>
      r.valuation?.metric === 'forward_per' && /non.?gaap|adjusted/i.test(r.basis || '')
        ? 'forward_per_adjusted'
        : r.valuation?.metric;
    const guides = ordered(
      officialRows()
        .filter((r) => r.is_forward !== false)
        .filter((r) => (valuationKey(r) === k ? r.scope === 'company' || !r.scope : comparableGuidance(r)))
        .map((r) => (valuationKey(r) === k ? { ...r, low: r.valuation.low, high: r.valuation.high } : r)),
    );
    const moneyCurrency =
      forecast.currency ||
      actual.find((r) => r.currency)?.currency ||
      estimates.find((r) => r.currency)?.currency;
    const chartable = (r) =>
      k.startsWith('forward_') || !moneyCurrency || !r.currency || r.currency === moneyCurrency;
    const converted = estimates.map((r) =>
      !chartable(r) && r.chart_currency === moneyCurrency && Plots.numeric(r.chart_values?.[k])
        ? { ...r, [k]: r.chart_values[k], currency: moneyCurrency }
        : r,
    );
    const separate = new Map();
    for (const r of converted.filter((r) => !chartable(r) && Plots.numeric(r[k]))) {
      if (!separate.has(r.currency)) separate.set(r.currency, []);
      separate.get(r.currency).push(r);
    }
    const latest = estimates.find((r) => Plots.numeric(r[k]));
    const longTerm =
      forecastFrequency === 'year'
        ? rowList(forecast.guidance).filter((r) => r.frequency === 'long_term')
        : [];
    const visibleMetrics = { ...forecastMetrics };
    const hasSeparateEstimate = estimates.some(
      (r) =>
        Plots.numeric(r.forward_per_adjusted) &&
        (r.forward_per !== r.forward_per_adjusted ||
          r.metric_basis?.forward_per !== r.metric_basis?.forward_per_adjusted),
    );
    if (!hasSeparateEstimate && k !== 'forward_per_adjusted') delete visibleMetrics.forward_per_adjusted;
    const phases = {
      ready: '공개 추정치 확인',
      pending: '애널리스트 추정치 조회 중',
      queued: '애널리스트 추정치 조회 대기',
      loading: '애널리스트 추정치 조회 중',
      no_coverage: '조회한 제공처에 공개 추정치 미수록',
      retry: '제공처 요청 제한으로 재조회 대기',
      error: '애널리스트 추정치 조회 실패',
    };
    const status = forecast.consensus_status || forecast.status;
    const retryNames = { factset: 'FactSet', spglobal: 'S&P Global (Stock Analysis)', yahoo: 'Yahoo Finance' };
    const retrySources = forecast.collection?.retry_sources || forecast.retry_sources || [];
    const waitingLabels = retrySources.map((x) => {
      const at = Date.parse(forecast.provider_retries?.[x]?.at || forecast.collection?.retry_at || forecast.retry_at || '');
      const when = Number.isFinite(at) ? new Date(at).toLocaleString('ko-KR', { timeZoneName: 'short' }) + ' 이후' : '';
      return joined(retryNames[x] || x, when);
    });
    $('#forecast-content').innerHTML =
      workTabs('forecast-frequency', frequencies, forecastFrequency) +
      workTabs('forecast-metric', visibleMetrics, k) +
      hint(
        joined(
          latest ? '첫 전망 ' + latest._period.label + ' · ' + fmt(latest[k], metricUnit(latest)) : '',
          latest ? earningsBasis(latest, k) : '',
          forecast.collection?.message || phases[forecast.collection?.state],
          status !== forecast.collection?.state ? phases[status] || status : '',
          waitingLabels.length ? (status === 'ready' ? '추가 조회 대기 · ' : '') + waitingLabels.join(', ') : '',
        ),
      ) +
      (forecast.collection?.state === 'error'
        ? '<button class="small-action" data-work="reload-forecast">다시 조회</button>'
        : '') +
      (k.startsWith('forward_') && !forecast.market?.price_date
        ? '<p class="work-hint" id="forecast-price-progress">' +
          safe('선행 배수 계산용 종가 · ' + priceProgress(state.company?.prices || {})) +
          '</p>'
        : '') +
      (!k.startsWith('forward_') && moneyCurrency ? hint('차트 표시 통화 ' + moneyCurrency) : '') +
      (k === 'forward_psr' && forecast.market?.market_cap_source
        ? '<p class="work-hint">' +
          link(forecast.market.market_cap_source, '해당 종가 기준 시가총액 ↗') +
          '</p>'
        : '') +
      (estimates.some((r) => revenueComparison(r, k))
        ? hint('제공처 간 예상 매출에 차이가 있는 기간은 아래 전망표에 두 원값과 채택 여부를 표시했습니다.')
        : '') +
      consensusChart(
        actual.filter(chartable),
        converted.filter(chartable),
        guides.filter((r) => !r._period.ordinal || (!actual.length && !estimates.length)),
      ) +
      [...separate.entries()]
        .map(
          ([curr, rows]) =>
            '<h3 class="subhead">원표시 통화 컨센서스 · ' +
            safe(curr) +
            '</h3>' +
            hint('공시 통화로 환산할 기준 환율이 없어 이 통화의 추정치를 별도로 표시했습니다.') +
            consensusChart([], rows, []),
        )
        .join('') +
      (k === 'operating_income' && latest
        ? hint(
            '실적은 공시 영업이익입니다. 제공처의 EBIT 추정치에는 영업외 항목이나 조정 항목이 포함될 수 있습니다.',
          )
        : '') +
      '<h3 class="subhead">애널리스트 컨센서스</h3>' +
      (estimates.length
        ? table(
            ['회계 기간', forecastMetrics[k], '가격·집계 기준', '출처'],
            estimates.map((r) => [
              safe(r._period.label) + periodCaption(r),
              safe(fmt(r[k], metricUnit(r))) +
                (earningsBasis(r, k)
                  ? '<small class="datum-date">' + safe(earningsBasis(r, k)) + '</small>'
                  : ''),
              wrap(safe(estimateInfo(r) || '기준 정보 미공개') + comparisonMarkup(r, k)),
              wrap(
                estimateLink(r, k) +
                  ' ' +
                  (k.startsWith('forward_') &&
                  r.price_date &&
                  !/^제공사가 발표/.test(r.metric_basis?.[k] || '')
                    ? link(forecast.market?.price_source, '기준 주가 ↗')
                    : r.chart_fx
                      ? (r.chart_fx.sources?.length ? r.chart_fx.sources : [r.chart_fx.source])
                          .map(u => link(u, /bcra\.gob\.ar/.test(u) ? 'BCRA 기준 환율 ↗' : /ecb\.europa\.eu/.test(u) ? 'ECB 기준 환율 ↗' : '기준 환율 ↗')).join(' · ')
                      : ''),
              ),
            ]),
          )
        : emptyMarkup('해당 기간의 기관별 추정 평균이 아직 확보되지 않았습니다.')) +
      (actual.some((r) => Plots.numeric(r[k]))
        ? '<details class="more-list"><summary>공시 실적과 원문</summary>' +
          table(
            ['회계 기간', forecastMetrics[k], '자료일', '공시'],
            actual
              .filter((r) => Plots.numeric(r[k]))
              .slice()
              .reverse()
              .map((r) => [
                safe(r._period.label),
                safe(fmt(r[k], metricUnit(r))),
                safe(r.filed || r.date || '—'),
                link(metricSource(r), '원문 ↗'),
              ]),
          ) +
          '</details>'
        : '') +
      (forecastFrequency === 'year' && k === 'revenue'
        ? rowList(forecast.notes)
            .map(
              (n) =>
                '<p class="work-hint">' + safe(n.text) + ' ' + link(n.source, '비교 기준 공시 ↗') + '</p>',
            )
            .join('')
        : '') +
      '<h3 class="subhead">회사 공식 가이던스</h3>' +
      guideTable() +
      (longTerm.length ? '<h3 class="subhead">회사 중장기 목표</h3>' + guideTable(longTerm) : '');
  }
  document.addEventListener('change', (e) => {
    if (e.target.dataset.series === 'contract') {
      seriesView.contract = e.target.value;
      seriesView.page = 0;
      openSeries(seriesView.id, true);
    }
  });
  async function coverage() {
    closeMenu();
    const stamp = version;
    let html =
      '<div class="work-actions"><a class="light-button" href="/api/research-coverage/listings.csv" download>거래소별 전체 종목 CSV ↓</a><a class="light-button" href="/api/research-coverage/issuer-reviews.csv" download>회사별 분류 판정 CSV ↓</a><a class="light-button" href="/api/research-coverage/industries.csv" download>전 종목 산업 분류 근거 CSV ↓</a><a class="light-button" href="/api/research-coverage/minerals.csv" download>광물 분류 검토 내역 CSV ↓</a><a class="light-button" href="/api/research-coverage/forecasts.csv" download>전 종목 전망 현황 CSV ↓</a><a class="light-button" href="/api/research-coverage/revenue.csv" download>회사별 최근 매출 교정 CSV ↓</a></div><h3 class="subhead">조사 진행률</h3>';
    html='<div id="window-counts"></div><p><a class="light-button" href="/api/research-coverage/diligence.csv" download>최근 3년 종목별 검토 결과 CSV ↓</a></p>'+html;
    let snapshot;
    function showCounts() {
      const target=$('#window-counts');
      if(!target || !snapshot?.totals || stamp!==version) return;
      const venues=Object.keys(snapshot.totals), labels=snapshot.labels;
      const w=snapshot.filing_window;
      const audit=snapshot.per_audit || {};
      target.innerHTML='<h3 class="subhead">최근 3년 항목별 확인 현황</h3>'+hint(joined(snapshot.start+' ~ '+snapshot.end,'동일 종가일 비교 '+snapshot.asof,'집계 '+snapshot.generated.slice(0,10)))+
        (w?hint(joined('발행사 '+fmt(snapshot.issuers,'곳'),'공시 목록 '+fmt(w.listed,'건'),'본문 확보 '+fmt(w.bodies_reviewed,'건'),'첨부 확보 '+fmt(w.exhibits_reviewed,'건'),'본문·첨부 전체 확인 '+fmt(w.filings_reviewed,'건'))):'')+
        (Object.keys(audit).length?hint(joined('PER 보통주 순이익 독립 대조','공시액·반올림 일치 '+fmt((audit['공시액 일치']||0)+(audit['공시·반올림 범위 일치']||0),'종목'),
          '금액·단위 재검토 '+fmt((audit['공시 기간·금액 차이']||0)+(audit['SEC 태그 단위 재확인']||0),'종목'),
          audit['공시상 순손실 확인']?'손실 범위 확인 '+fmt(audit['공시상 순손실 확인'],'종목'):'')): '')+
        table(['항목',...venues],Object.entries(labels).map(([key,label])=>[safe(label),...venues.map(venue=>{
          const counts=snapshot.totals[venue];
          const yes=['값 확인','공시 근거 있음','세부 사업 확인'].reduce((s,tag)=>s+(counts[key+'|'+tag] || 0),0);
          return fmt(yes)+' / '+fmt(counts['종목']);
        })]));
    }
    showDialog('조사·데이터 현황', html + '<div id="listing-counts"></div>' + hint('공시와 세부 사업 현황을 집계하고 있습니다.'), 'coverage');
    request('/api/research-coverage/diligence').then(r=>{snapshot=r;showCounts();}).catch(()=>{});
    request('/api/research-coverage/exchanges').then((rows) => {
      const target = $('#listing-counts');
      if (target && stamp === version && Array.isArray(rows)) target.innerHTML = table(
        ['상장 거래소', '검색 가능 종목', '발행사'],
        rows.map((r) => [safe(r.exchange), fmt(r.securities), fmt(r.issuers)]),
      );
    }).catch(() => {});
    const [work, vendors] = await Promise.allSettled([
      request('/api/research-coverage'),
      request('/api/data-providers'),
    ]);
    if (stamp !== version || !$('#dialog').open || dialogMode !== 'coverage') return;
    if (work.status === 'fulfilled') {
      const d = work.value;
      html +=
        hint(joined(Plots.numeric(d.total) ? '대상 ' + fmt(d.total, '개') : '', d.asof)) +
          (d.exchanges?.length ? table(
            ['상장 거래소', '검색 가능 종목', '발행사', 'SEC 공시목록', 'FDIC 분기 공시', '세부 사업 확인 기업'],
            d.exchanges.map((r) => [safe(r.exchange), fmt(r.securities), fmt(r.issuers), fmt(r.filings), fmt(r.fdic), fmt(r.verified)]),
          ) : '') +
        table(
          ['조사 항목', '확인 수', '집계 기준'],
          rowList(d.metrics).map((m) => [safe(m.label), safe(fmt(m.count)), wrap(safe(m.definition))]),
        );
    } else html += retry('coverage', work.reason.message);
    html += '<h3 class="subhead">데이터 제공처와 이용 조건</h3>';
    if (vendors.status === 'fulfilled') {
      const providers = rowList(vendors.value.items);
      html += providers.length
        ? table(
            ['제공처', '구분·비용', '상품·자료 범위', '이력·접근 방식', '이용 권리'],
            providers.map((p) => [
              wrap(link(p.url, p.name + ' ↗') || safe(p.name)),
              wrap(safe(joined(p.tier, p.price))),
              wrap(safe(Array.isArray(p.products) ? p.products.join(' · ') : p.products)),
              wrap(safe(joined(p.history, p.access))),
              wrap(safe(p.rights)),
            ]),
          )
        : emptyMarkup('등록된 데이터 제공처가 없습니다.');
    } else html += retry('coverage', vendors.reason.message);
    showDialog('조사·데이터 현황', html, 'coverage');
    showCounts();
  }
  document.addEventListener('click', (e) => {
    const b = e.target.closest('[data-work]');
    if (!b) return;
    const actions = {
      'reload-diligence': loadDiligence,
      'owners-prev': () => moreOwners(Math.max(0,ownerOffset-25)),
      'owners-next': () => moreOwners(ownerOffset+25),
      filings: () => moreFilings(Number(b.dataset.offset)),
      'reload-pack': () => loadPack(true),
      'reload-industry': loadIndustry,
      'indicator-series': () => openSeries(b.dataset.id),
      coverage,
      'return-metric': () => {
        if (returnMetrics[b.dataset.id]) {
          returnMetric = b.dataset.id;
          renderReturns();
        }
      },
      'download-series': downloadObservations,
      'series-prev': () => {
        seriesView.page--;
        openSeries(seriesView.id, true);
      },
      'series-next': () => {
        seriesView.page++;
        openSeries(seriesView.id, true);
      },
      'reload-forecast': () => loadForecast(true, true),
      'forward-shortcut': () => {
        const key = b.dataset.id;
        if (forecastMetrics[key]) {
          forecastMetric = key;
          forecastFrequency = 'year';
          if (forecast) renderForecast();
          else loadForecast();
        }
      },
      'forecast-metric': () => {
        if (forecastMetrics[b.dataset.id]) {
          forecastMetric = b.dataset.id;
          renderForecast();
        }
      },
      'forecast-frequency': () => {
        if (frequencies[b.dataset.id]) {
          forecastFrequency = b.dataset.id;
          renderForecast();
        }
      },
    };
    actions[b.dataset.work]?.();
    if (['forecast-frequency', 'forecast-metric', 'return-metric'].includes(b.dataset.work))
      document
        .querySelector('[data-work="' + b.dataset.work + '"][aria-pressed="true"]')
        ?.focus({ preventScroll: true });
  });
  return { open, shareholder, pricesChanged, coverage, industryLink, industryCode: () => industry };
})();
