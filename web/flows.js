'use strict';
const periods = { today: '오늘', yesterday: '어제', '1w': '1주', '4w': '4주', '3m': '3달', '6m': '6달', '1y': '1년' };
const sorts = { pct: '증가율순', delta: '증가액순' };
const el = (id) => document.getElementById(id);
const COLUMNS = 8;
let runId, period = 'today', sector = '', sortField = 'pct', memberSort = 'delta';
let timer, token = 0, sip = false, cachedDetail = '', lastResult, lastTable = '', refreshing = false, refreshError = '';

/* One detail row is reused, so a refresh never closes the sector a person is reading. */
const detailHost = h('div', { class: 'detail', tabindex: '-1' });
const detailRow = h('tr', { class: 'detail-row' }, h('td', { colspan: COLUMNS }, detailHost));

/* A rank bar only sits under the column the table is sorted by. */
function metric(text, value, peak, key) {
  return cell(key ? h('div', null, text, meter(value, peak)) : text, tone(value) + (key ? ' key' : ''));
}

const company = (p) => h('a', { href: '/?ticker=' + encodeURIComponent(p.ticker) }, p.ticker + ' · ' + p.name);

function loginButton() {
  return h('button', {
    type: 'button', class: 'link-btn',
    onclick: async () => {
      try {
        const x = await getJSON('/api/login', { method: 'POST' });
        if (x.url && new URL(x.url).protocol === 'https:') location.assign(x.url);
      } catch (e) { el('status').textContent = e.message; }
    },
  }, 'Codex 로그인');
}

function sourceLink(e) {
  try {
    const u = new URL(e.url);
    if (u.protocol !== 'https:') return h('span', null, e.label);
    return h('a', { href: u.href, target: '_blank', rel: 'noopener noreferrer' }, e.label + (e.date ? ' · ' + e.date : '') + ' ↗');
  } catch { return h('span', null, e.label); }
}

function address(push = false) {
  const u = new URL(location.href);
  const wanted = { run: runId, period, sector, sort: sortField === 'pct' ? '' : sortField };
  for (const [key, value] of Object.entries(wanted)) {
    if (value) u.searchParams.set(key, value); else u.searchParams.delete(key);
  }
  history[push ? 'pushState' : 'replaceState']({}, '', u);
}

const periodControl = segmented('분석 기간', Object.entries(periods), period, (key) => {
  period = key; sector = ''; runId = ''; address(true); enter();
});
const sortControl = segmented('정렬 기준', Object.entries(sorts), sortField, (key) => {
  sortField = key; address(); if (lastResult) render(lastResult);
});
el('periods').append(periodControl.element);
el('sort').append(sortControl.element);

function readAddress() {
  const q = new URLSearchParams(location.search);
  runId = q.get('run');
  period = Object.hasOwn(periods, q.get('period')) ? q.get('period') : 'today';
  sector = q.get('sector') || '';
  sortField = Object.hasOwn(sorts, q.get('sort')) ? q.get('sort') : 'pct';
  periodControl.set(period);
  sortControl.set(sortField);
}

function selectionState(r) {
  if (!lastResult.run.model) return '저장 순위';
  if (!lastResult.targets.includes(r.code)) return '상세에서 보기';
  if (r.selection_state === 'active') return 'Luna 분석 중';
  if (r.selection_state === 'queued') return '분석 요청됨';
  if (r.issue) return '검증 보류';
  return '시작 전';
}

function method(w, feed) {
  const target = el('formula');
  target.replaceChildren();
  if (w) target.append(h('p', null, '관측 ' + w.current[0] + ' ~ ' + w.current.at(-1) + ' · 기준 ' + w.base[0] + ' ~ ' + w.base.at(-1) +
    ' · ' + w.current.length + '거래일 대 ' + w.base.length + '거래일'));
  target.append(
    h('p', null, (feed === 'SIP' ? '미국 통합시세의 정규장 구간별 VWAP × 거래량 합계' : '마감 일봉의 종가 × 거래량') +
      '로 거래대금을 추정합니다. 증가율은 (관측 평균 ÷ 기준 평균 − 1) × 100, 증가액은 두 평균의 차이입니다.'),
    h('p', null, '오늘·어제는 직전 20거래일, 그 밖의 기간은 바로 앞 같은 수의 거래일과 비교합니다. 장중에는 과거에도 개장 후 같은 시간까지만 합산합니다. 거래대금은 매도·매수 양쪽이 체결한 규모입니다.'),
    h('p', null, '한 종목은 대표 섹터 한 곳에 배정합니다. 세부 섹터는 소속 종목이 10개 이상이면 그대로 두고, 그보다 적으면 바로 위 상위 섹터로 합칩니다. 상위 섹터는 합쳐진 종목이 5개 이상일 때만 순위에 올립니다. 이름 뒤에 "그 외 세부"가 붙은 섹터는 하위 세부 섹터로 따로 올라간 종목을 뺀 나머지입니다.'),
    h('p', null, '두 기간의 시세가 모두 있는 종목만 비교하며 시장 대비 수익률은 집계된 나스닥 종목의 동일가중 평균이 기준입니다.'),
    h('p', { class: 'small' }, '장중 데이터 연결 · 서버 환경에 무료 Alpaca 데이터 키 APCA_API_KEY_ID와 APCA_API_SECRET_KEY를 설정하고 DRAKOS를 다시 시작하세요. 키 연결 전에는 마감 일봉을 사용합니다.'));
}

/* ----- sector table -------------------------------------------------------------------------- */
function rankedRows(d) {
  const onlyPicks = el('only-picks').checked;
  return d.sectors
    .filter((r) => r.code !== 'UNCLASSIFIED' && r.pct != null && r.included > 0)
    .filter((r) => !onlyPicks || (r.top && d.run.model && d.targets.includes(r.code)))
    .sort((a, b) => b[sortField] - a[sortField] || (a.code < b.code ? -1 : a.code > b.code ? 1 : 0));
}

function drawTable(d) {
  const rows = rankedRows(d);
  const section = h('div');
  section.append(h('div', { class: 'rank-head' },
    h('h2', null, '섹터별 거래대금 증가 순위'),
    h('span', { class: 'small' }, rows.length + '개 섹터 · ' + sorts[sortField] + ' · ' + periods[period])));
  const peak = Math.max(0, ...rows.map((r) => r[sortField]));
  const table = h('table', { class: 'data' });
  table.append(header([['순위', 'rank'], ['섹터', 'l'], '증가율', '증가액', ['시장 대비', 'hide-sm'], ['집계 종목', 'hide-sm'], ['증가액 1위', 'l hide-sm'], ['AI 1위', 'l hide-sm']]));
  const body = h('tbody');
  rows.forEach((r, i) => {
    const automatic = d.targets.includes(r.code);
    const open = sector === r.code;
    const tr = h('tr', { 'data-code': r.code, class: open ? 'is-open' : '' });
    tr.append(
      cell(i + 1, 'rank'),
      cell(h('div', { class: 'cell-sector' }, h('button', { type: 'button', 'aria-expanded': String(open), onclick: () => openSector(r.code) },
        h('b', null, r.name), r.path && r.path !== r.name ? h('span', null, r.path) : null)), 'l'),
      metric(percent(r.pct, true), r.pct, peak, sortField === 'pct'),
      metric(money(r.delta, true), r.delta, peak, sortField === 'delta'),
      cell(points(r.relative), tone(r.relative) + ' hide-sm'),
      cell(r.included + ' / ' + r.total, 'hide-sm'),
      cell(r.leader ? h('div', { class: 'cell-stock' }, stockLink(r.leader.ticker, '')) : '–', 'l hide-sm'),
      cell(automatic && r.top && d.run.model ? h('div', { class: 'cell-stock' }, stockLink(r.top.ticker, '')) : selectionState(r), 'l hide-sm' + (automatic && r.top ? '' : ' state')));
    body.append(tr);
  });
  table.append(body);
  section.append(h('div', { class: 'table-wrap' }, table));
  if (!rows.length) {
    section.append(h('p', { class: 'empty' }, el('only-picks').checked ? '이 기간의 AI 선정 결과가 아직 없습니다.' : '두 비교 구간의 거래 데이터가 필요합니다.'));
  }
  const missing = d.sectors.filter((g) => g.code === 'UNCLASSIFIED' || g.pct == null || g.included === 0);
  if (missing.length) {
    const list = h('details', { class: 'excluded-list' }, h('summary', null, '순위에서 빠진 항목 ' + missing.length + '개'));
    for (const g of missing) list.append(h('button', { type: 'button', class: 'link-btn', onclick: () => openSector(g.code) }, g.name + ' (' + g.included + '/' + g.total + ')'), ' ');
    section.append(list);
  }
  return section;
}

function placeDetail() {
  const row = sector && el('ranks').querySelector('tr[data-code="' + CSS.escape(sector) + '"]');
  if (row) { row.after(detailRow); fitDetail(detailHost); } else detailRow.remove();
  for (const tr of el('ranks').querySelectorAll('tr[data-code]')) {
    const open = tr.dataset.code === sector;
    tr.classList.toggle('is-open', open);
    tr.querySelector('button')?.setAttribute('aria-expanded', String(open));
  }
}

function openSector(code) {
  sector = sector === code ? '' : code;
  address(true);
  cachedDetail = '';
  if (!sector) { placeDetail(); return; }
  placeDetail();
  load().then(() => {
    if (sector !== code) return;
    detailRow.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    detailHost.focus({ preventScroll: true });
  });
}

/* ----- sector detail ------------------------------------------------------------------------- */
function memberTable(d) {
  const members = [...d.members].sort((a, b) => b[memberSort] - a[memberSort] || (a.ticker < b.ticker ? -1 : 1));
  const table = h('table', { class: 'data' });
  table.append(header([['순위', 'rank'], ['종목', 'l'], ['세부 업종', 'l hide-sm'], '거래대금 증가율', '증가액', '시장 대비', ['섹터 대비', 'hide-sm'], ['분류 근거', 'l hide-sm']]));
  const body = h('tbody');
  const peak = Math.max(0, ...members.map((m) => m[memberSort]));
  members.forEach((m, i) => {
    const basis = m.classification_source ? sourceLink({ url: m.classification_source, label: '공시 원문', date: '' }) : '–';
    body.append(h('tr', null,
      cell(i + 1, 'rank'),
      cell(h('div', { class: 'cell-stock' }, stockLink(m.ticker, m.name)), 'l'),
      cell(m.detail_sector && m.detail_sector !== d.name ? m.detail_sector : '–', 'l hide-sm muted'),
      metric(percent(m.pct, true), m.pct, peak, memberSort === 'pct'),
      metric(money(m.delta, true), m.delta, peak, memberSort === 'delta'),
      cell(points(m.relative), tone(m.relative)),
      cell(points(m.sector_relative), tone(m.sector_relative) + ' hide-sm'),
      cell(basis, 'l hide-sm')));
  });
  table.append(body);
  return h('div', { class: 'table-wrap' }, table);
}

function drawDetail(d) {
  detailHost.replaceChildren();
  const head = h('div', { class: 'detail-head' },
    h('div', null, h('h2', null, d.name + ' · ' + periods[period]), d.path && d.path !== d.name ? h('p', { class: 'small' }, d.path) : null),
    h('button', { type: 'button', class: 'link-btn', onclick: () => openSector(d.code) }, '접기'));
  detailHost.append(head,
    h('p', { class: 'small' }, '관측 ' + d.window.current[0] + ' ~ ' + d.window.current.at(-1) + ' · 기준 ' + d.window.base[0] + ' ~ ' + d.window.base.at(-1) +
      (d.window.intraday ? ' · 정규장 동일 시각 누계' : ' · 거래일 일평균')),
    h('dl', { class: 'facts' },
      ...[['거래대금 증가율', percent(d.pct, true)], ['증가액', money(d.delta, true)], ['관측 / 기준', money(d.current) + ' / ' + money(d.base)],
        ['시장 대비 수익률', points(d.relative)], ['거래 증가 종목', d.rising + ' / ' + d.included],
        ['1위 종목 기여도', percent(d.leader_share)], ['시장 거래대금 비중 변화', points(d.share_change)]]
        .map(([label, value]) => h('div', null, h('dt', null, label), h('dd', null, value)))));
  const tools = h('div', { class: 'detail-tools' }, h('h3', null, '소속 종목 ' + d.members.length + '개'));
  const memberSortControl = segmented('종목 정렬', Object.entries(sorts), memberSort, (key) => { memberSort = key; cachedDetail = ''; drawDetail(d); });
  tools.append(memberSortControl.element);
  detailHost.append(tools, memberTable(d));
  if (d.excluded.length) {
    detailHost.append(h('p', { class: 'small excluded-list' }, '비교 구간 부족 또는 기준 거래대금 0 · ',
      ...d.excluded.flatMap((t) => [h('a', { href: '/?ticker=' + encodeURIComponent(t) }, t), ' '])));
  }
  const picks = d.run.model ? d.picks || [] : [];
  if (!picks.length) {
    const summary = lastResult?.sectors.find((g) => g.code === d.code) || {};
    detailHost.append(h('p', { class: 'small state-line' }, d.issue || selectionState(summary)));
    if (d.run.model && d.included && d.code !== 'UNCLASSIFIED' && !['active', 'queued'].includes(summary.selection_state)) {
      const first = h('button', {
        type: 'button', class: 'btn',
        onclick: async () => {
          first.disabled = true;
          const id = runId, chosen = period;
          clearTimeout(timer); ++token;
          try {
            const r = await getJSON('/api/flows/runs/' + runId + '/sectors/' + encodeURIComponent(d.code) + '/prioritize?period=' + period, { method: 'POST' });
            if (id !== runId || chosen !== period) return;
            refreshing = false; first.textContent = r.queued ? '우선 검토 요청됨' : '분석 상태 갱신 중'; cachedDetail = ''; await load();
          } catch (e) { first.disabled = false; el('status').textContent = e.message; }
        },
      }, 'AI 종목 순위 보기');
      detailHost.append(h('div', { class: 'detail-actions' }, first));
    }
    return;
  }
  const list = h('ol', { class: 'picks' });
  picks.forEach((p, i) => {
    const item = h('li', { class: 'pick' }, h('h3', null, (i + 1) + '위 ', company(p)),
      h('p', null, p.reason), h('p', null, '순위를 가른 근거 · ' + p.comparison), h('p', null, '반대 근거와 위험 · ' + p.risk));
    const seen = d.members.find((m) => m.ticker === p.ticker);
    if (seen) item.append(h('p', { class: 'small' }, '같은 기간의 계산값 · 거래대금 ' + percent(seen.pct, true) + ' (' + money(seen.delta, true) + ') · 시장 대비 ' + points(seen.relative) + ' · 섹터 대비 ' + points(seen.sector_relative)));
    if (p.gaps) item.append(h('p', { class: 'small' }, '미확인 항목 · ' + p.gaps));
    const refs = h('details', null, h('summary', null, '선정 근거와 출처'));
    for (const e of p.sources) {
      refs.append(h('div', { class: 'source' }, sourceLink(e)));
      if (typeof e.value === 'string') refs.append(h('p', { class: 'small' }, e.value));
    }
    item.append(refs);
    list.append(item);
  });
  detailHost.append(h('h3', { style: 'margin-top:22px' }, 'AI 선정 종목'), list);
}

/* ----- page ---------------------------------------------------------------------------------- */
function render(d) {
  lastResult = d;
  el('pick-filter').hidden = false;
  const r = d.run, w = d.window, active = ['queued', 'running'].includes(r.state);
  const targets = new Set(d.targets);
  const selected = d.sectors.filter((g) => targets.has(g.code) && g.top && r.model).length;
  el('start').textContent = periods[period] + ' 종목 선정 ' + (d.banner ? '완료' : '시작');
  el('start').disabled = !r.model || !!d.banner || (active && !!r.auto_started);
  const unclassified = d.sectors.find((g) => g.code === 'UNCLASSIFIED');
  const instant = w ? new Date(w.cutoff).toLocaleString('sv-SE', { timeZone: 'America/New_York' }).slice(0, 16) : '집계 중';
  el('status').textContent = [refreshing ? '순위 갱신 중' : r.model ? r.stage : '이전 저장 순위', refreshError,
    '시세 확보 ' + r.collected + ' / ' + r.target + '종목', active && r.examined ? '수집 점검 ' + r.examined + '종목' : '',
    '상위 섹터 Luna 선정 ' + selected + ' / ' + targets.size, unclassified ? '대표 섹터 미분류 또는 통합 기준 미달 ' + unclassified.total + '종목' : '',
    '기준 ' + instant + ' ET', d.source === 'SIP' ? (w?.intraday ? '15분 이상 지연 · 장중' : '통합시세 · 마감') : 'Yahoo 일봉 · 마감',
    r.collected < r.target ? '시세를 확보한 종목 기준 잠정 순위' : '', r.warning, r.error].filter(Boolean).join('  ·  ');
  const controls = el('controls');
  controls.replaceChildren();
  if (r.error || d.sectors.some((g) => g.issue)) {
    controls.append(h('button', {
      type: 'button', class: 'link-btn',
      onclick: async () => {
        try {
          const account = await getJSON('/api/flows/connection');
          controls.replaceChildren(h('span', { class: 'small' }, account.model + ' · ' + account.message));
          if (!account.authenticated) controls.append(loginButton());
        } catch (e) { el('status').textContent = e.message; }
      },
    }, 'Luna 연결 확인'));
  }
  const banner = el('banner');
  banner.replaceChildren();
  banner.hidden = !(d.banner && r.model);
  if (d.banner && r.model) {
    const name = company(d.banner);
    name.className = 'hero-name';
    banner.append(h('h2', null, '상위 섹터 주목 종목 · ' + periods[period]), name,
      h('p', null, d.banner.sector + ' · ' + d.banner.reason),
      h('p', { class: 'small' }, '두 순위표 상위 20위 · 중복 제외 ' + targets.size + '개 섹터 기준'));
    const winner = d.sectors.find((g) => g.top?.ticker === d.banner.ticker);
    if (winner) banner.append(h('button', { type: 'button', class: 'link-btn', onclick: () => openSector(winner.code) }, '섹터 선정 근거'));
  }
  method(w, d.source);
  const tableKey = JSON.stringify([runId, period, r.state, el('only-picks').checked, sortField, d.sectors]);
  if (lastTable === tableKey) return;
  lastTable = tableKey;
  const oldScroll = el('ranks').querySelector('.table-wrap');
  const [top, left] = oldScroll ? [oldScroll.scrollTop, oldScroll.scrollLeft] : [0, 0];
  el('ranks').replaceChildren(drawTable(d));
  placeDetail();
  const wrap = el('ranks').querySelector('.table-wrap');
  if (wrap) { wrap.scrollTop = top; wrap.scrollLeft = left; }
}

async function enter() {
  clearTimeout(timer);
  ++token; lastResult = null; lastTable = ''; cachedDetail = ''; refreshing = true; refreshError = '';
  detailRow.remove();
  el('start').textContent = periods[period] + ' 종목 선정 시작'; el('start').disabled = true;
  el('status').textContent = periods[period] + ' 순위 갱신 중';
  el('ranks').replaceChildren(h('div', { class: 'skeleton', 'aria-hidden': 'true' }));
  el('banner').hidden = true; el('banner').replaceChildren(); el('controls').replaceChildren();
  await load(true);
}

async function load(refresh = false) {
  const sequence = ++token;
  clearTimeout(timer);
  const q = '?period=' + period;
  try {
    if (refresh || refreshing || !runId) {
      const latest = await getJSON((refresh ? '/api/flows/refresh' : '/api/flows/latest') + q, { method: refresh ? 'POST' : 'GET' });
      if (sequence !== token) return;
      sip = latest.sip; refreshing = latest.refreshing; refreshError = latest.refresh_error;
      if (latest.id !== runId) { runId = latest.id; cachedDetail = ''; address(); }
    }
    if (!runId) {
      el('status').textContent = refreshError || '저장된 시세로 섹터 순위를 계산하는 중입니다. 처음 한 번은 몇 분 걸릴 수 있습니다.';
      method(null, sip ? 'SIP' : 'Yahoo');
      if (refreshing) timer = setTimeout(load, 2000);
      return;
    }
    const base = '/api/flows/runs/' + encodeURIComponent(runId);
    const d = await getJSON(base + q);
    if (sequence !== token) return;
    render(d);
    const summary = sector && d.sectors.find((g) => g.code === sector);
    if (summary) {
      const detail = await getJSON(base + '/sectors/' + encodeURIComponent(sector) + q);
      if (sequence !== token) return;
      const key = JSON.stringify([runId, detail.picks, sector, period, detail.issue, summary.selection_state, refreshing, memberSort]);
      if (key !== cachedDetail) { drawDetail(detail); cachedDetail = key; }
      placeDetail();
    } else if (sector) {
      sector = ''; address(); placeDetail();
    }
    if (refreshing || ['queued', 'running'].includes(d.run.state)) timer = setTimeout(load, refreshing ? 2000 : 3500);
  } catch (e) {
    if (sequence === token) {
      el('status').textContent = e.message; el('start').disabled = true;
      el('ranks').querySelector('.skeleton')?.remove();
    }
  }
}

el('start').onclick = async () => {
  const id = runId, p = period;
  clearTimeout(timer); ++token; el('start').disabled = true;
  try {
    await getJSON('/api/flows/runs?period=' + p + '&rid=' + encodeURIComponent(id), { method: 'POST' });
    if (id === runId && p === period) { refreshing = false; await load(); }
  } catch (e) {
    if (id === runId && p === period) { el('status').textContent = e.message; el('start').disabled = false; }
  }
};
el('only-picks').onchange = () => { if (lastResult) { lastTable = ''; render(lastResult); } };
window.addEventListener('popstate', () => { readAddress(); enter(); });
readAddress();
enter();
