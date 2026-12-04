'use strict';
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const safe = (v) =>
  String(v ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
function validURL(value) {
  try {
    const u = new URL(value);
    return /^https?:$/.test(u.protocol) ? u.href : '';
  } catch {
    return '';
  }
}
function link(url, title = '원문 ↗') {
  const href = validURL(url);
  return href
    ? '<a href="' + safe(href) + '" target="_blank" rel="noopener noreferrer">' + safe(title) + '</a>'
    : '';
}
const paths = {
  overview: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  chart: 'M3 4v16h18 M6 15l4-5 4 3 6-8',
  graph: 'M3 9h5v5H3z M16 3h5v5h-5z M16 16h5v5h-5z M8 11.5h4 M12 5.5v13 M12 5.5h4 M12 18.5h4',
  activity: 'M2 12h4l3-7 5 14 3-8 2 1h3',
  people:
    'M15 20v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2 M10 10a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z M16 4a3 3 0 0 1 0 6 M18 14a4 4 0 0 1 3 4v2',
  chat: 'M4 4h16v12H9l-5 4z M8 8h8 M8 12h5',
  book: 'M3 4c3-1 6-1 9 1 3-2 6-2 9-1v15c-3-1-6-1-9 1-3-2-6-2-9-1z M12 5v15',
  search: 'M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13z M16 16l5 5',
  sliders: 'M3 7h7 M14 7h7 M3 17h11 M18 17h3 M10 4v6 M16 14v6',
  chevron: 'm9 5 7 7-7 7',
  table: 'M3 4h18v16H3z M3 9h18 M3 14h18 M10 4v16',
  x: 'm5 5 14 14 M19 5 5 19',
  menu: 'M3 6h18 M3 12h18 M3 18h18',
  up: 'M12 19V5 M5 12l7-7 7 7',
};
$$('[data-icon]').forEach((el) => {
  el.innerHTML =
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="' + paths[el.dataset.icon] + '"/></svg>';
});
const metrics = [
  ['revenue', '매출', 'money'],
  ['operating_income', '영업이익', 'money'],
  ['net_income', '순이익', 'money'],
  ['operating_margin', '영업이익률', 'percent'],
  ['roic', 'ROIC', 'percent'],
  ['per', 'PER', 'multiple'],
  ['turnover', '거래대금', 'money'],
  ['pbr', 'PBR', 'multiple'],
  ['psr', 'PSR', 'multiple'],
  ['price', '주가', 'price'],
  ['sma', '이동평균', 'price'],
  ['price_z', '주가 Z점수', 'score'],
];
const formulas = {
  revenue: '단일 회계분기 매출',
  operating_income: '단일 회계분기 영업이익',
  net_income: '단일 회계분기 지배기업 귀속 순이익',
  operating_margin: '분기 영업이익 ÷ 분기 매출',
  roic: '최근 4분기 세후영업이익 ÷ 평균 투하자본',
  per: '분기 말 시가총액 ÷ 당시 공개된 최근 4분기 보통주 순이익',
  turnover: '일별 추정 거래대금 · 마감 종가 × 거래량 (USD)',
  pbr: '분기 말 시가총액 ÷ 당시 공개된 최근 보통주 자본',
  psr: '분기 말 시가총액 ÷ 당시 공개된 최근 4분기 매출',
  price: '주식분할 조정 종가 (USD) · 점은 회계분기 말 마지막 거래일',
  sma: '같은 기간 정규장 종가의 단순 평균 (USD)',
  price_z: '(해당 종가 − 이동평균) ÷ 같은 기간 종가의 모집단 표준편차 · 0은 평균',
};
const state = {
  ticker: '',
  company: null,
  key: 'revenue',
  years: 10,
  priceWindow: 20,
  status: null,
  messages: [],
  search: [],
  activeIndex: -1,
  request: 0,
  chatRequest: 0,
  chatPending: new Set(),
  priceFailures: new Set(),
  taxonomy: null,
};
try {
  const saved = Number(localStorage.getItem('drakos.priceWindow'));
  if (Number.isSafeInteger(saved) && saved > 0) state.priceWindow=saved;
} catch {}
$('#price-days').value=state.priceWindow;
let windowCache;
function priceWindowRows(prices=state.company?.prices) {
  if (!prices) return [];
  if (windowCache?.prices!==prices || windowCache.window!==state.priceWindow)
    windowCache={prices,window:state.priceWindow,rows:Plots.priceWindows(prices,state.priceWindow)};
  return windowCache.rows;
}
function priceWindowReason(row) {
  const count=row?.count || 0;
  return count < state.priceWindow ? '연속 종가 '+count+' / '+state.priceWindow+'거래일' : '표준편차 0 · Z점수 산출 불가';
}
function showHistoricalPriceWindow() {
  const box=$('#historical-price-window');
  if (!box) return;
  const point=priceWindowRows().find(r=>r.date===box.dataset.date);
  box.textContent=point ? [state.priceWindow+'거래일 이동평균 '+valueText(point.sma,'price'),
    '주가 Z점수 '+valueText(point.price_z,'score'),!Plots.numeric(point.price_z) && priceWindowReason(point)].filter(Boolean).join(' · ') : '';
}
$('#price-window').onsubmit=e=>{
  e.preventDefault();
  const input=$('#price-days'), period=input.valueAsNumber;
  if (!Number.isSafeInteger(period) || period<1) {
    input.setCustomValidity('1 이상의 정수 거래일을 입력하세요.');
    input.reportValidity();
    return;
  }
  state.priceWindow=period;
  try {localStorage.setItem('drakos.priceWindow',String(period));} catch {}
  $('#price-window-status').textContent=period+'거래일 적용됨';
  if (state.company) {renderQuote(state.company);renderFinancial();showHistoricalPriceWindow();}
};
$('#price-days').oninput=e=>e.target.setCustomValidity('');
const koNames = {
  LRCX: '램리서치',
  NVDA: '엔비디아',
  AAPL: '애플',
  MSFT: '마이크로소프트',
  GOOG: '알파벳',
  GOOGL: '알파벳',
  AMAT: '어플라이드 머티어리얼즈',
  ASML: 'ASML',
  TSLA: '테슬라',
  AMZN: '아마존',
  AMD: 'AMD',
};
const kindName = (v) =>
  ({ common: '보통주', stock: '보통주', 'Common Stock': '보통주', ADR: 'ADR', adr: 'ADR' })[v] || v || '';
const sectorColors = ['#343932', '#727a6f', '#a0a79a', '#c3c8bf', '#d9dcd6', '#777b73'];
let querySequence = 0,
  timerSearch,
  timerPoll,
  timerToast,
  dialogMode = '';
const request = async (url, options = {}) => {
  const response = await fetch(url, {
    ...options,
    headers: { Accept: 'application/json', ...(options.headers || {}) },
  });
  let result;
  try {
    result = await response.json();
  } catch {
    throw new Error('서버 응답을 확인할 수 없습니다.');
  }
  if (!response.ok)
    throw new Error(
      typeof result.detail === 'string'
        ? result.detail
        : result.error || result.message || '요청 실패 (' + response.status + ')',
    );
  return result;
};
const api = (tail = '') => '/api/company/' + encodeURIComponent(state.ticker) + tail;
function toast(message) {
  $('#toast').textContent = message;
  $('#toast').hidden = false;
  clearTimeout(timerToast);
  timerToast = setTimeout(() => ($('#toast').hidden = true), 4200);
}
function notice(message) {
  const el = $('#error');
  el.textContent = message;
  el.hidden = !message;
}
function emptyMarkup(message) {
  return '<p class="empty">' + safe(message) + '</p>';
}
function valueText(value, type, currency = 'USD', minimumFractionDigits = 0) {
  if (!Plots.numeric(value)) return '—';
  if (type === 'multiple') {
    const n = Number(value);
    return n.toLocaleString('ko-KR', n && Math.abs(n) < 0.01 ? {maximumSignificantDigits: 2} : {minimumFractionDigits, maximumFractionDigits: 2}) + '배';
  }
  if (type === 'money') return Plots.compact(value) + ' ' + currency;
  if (type === 'score') return Number(value).toLocaleString('ko-KR',{minimumFractionDigits:2,maximumFractionDigits:2,signDisplay:'exceptZero'});
  if (type === 'price')
    return (
      Number(value).toLocaleString('ko-KR', { minimumFractionDigits: 2, maximumFractionDigits: 4 }) +
      ' ' +
      currency
    );
  return Plots.compact(value) + (type === 'percent' ? '%' : '');
}
function table(headers, rows) {
  return (
    '<div class="table-wrap" role="region" aria-label="데이터 표" tabindex="0"><table class="compact-table"><thead><tr>' +
    headers.map((s) => '<th scope="col">' + safe(s) + '</th>').join('') +
    '</tr></thead><tbody>' +
    rows.map((r) => '<tr>' + r.map((v) => '<td>' + v + '</td>').join('') + '</tr>').join('') +
    '</tbody></table></div>'
  );
}
function sourceList(src) {
  const items = (src || []).map((s) => link(s.url, s.title || s.url)).filter(Boolean);
  return items.length
    ? '<ul class="source-list">' + items.map((a) => '<li>' + a + '</li>').join('') + '</ul>'
    : '';
}
function srcValue(row) {
  return row?.url || row?.source || '';
}
function sourceAnchor(row) {
  return link(srcValue(row), '원문 ↗');
}
function showDialog(title, html, mode = '') {
  dialogMode = mode;
  $('#dialog-title').textContent = title;
  $('#dialog-body').innerHTML = html;
  if (!$('#dialog').open) $('#dialog').showModal();
}
$('#close-dialog').onclick = () => $('#dialog').close();
const reportPhases = { evidence: '공시 수집', research: '기업 조사', review: '근거 검증', edit: '기사 편집', publish: 'PDF 발행' };
let reportDesk, reportTimer;
function reportUrl(job, kind = 'html') {
  return '/api/reports/' + encodeURIComponent(job.report_id) + (kind ? '/' + kind : '');
}
function drawReport(desk) {
  const { latest, active, failed, busy, loaded, error } = desk;
  const job = active || failed;
  const status = { queued: '접수 대기', running: '조사 중', waiting_auth: 'Codex 로그인 대기', failed: '생성 중단' };
  $('#company-report').disabled = !latest && (busy || (!loaded && !error));
  $('#report-action-label').textContent = latest ? '리포트 보기' : busy ? '생성 요청 중'
    : active ? '생성 단계 보기' : error ? '다시 확인' : failed ? '리포트 다시 생성' : loaded ? '리포트 생성' : '리포트 확인 중';
  $('#report-regenerate').hidden = !latest;
  $('#report-regenerate').disabled = busy;
  $('#report-regenerate').textContent = busy ? '생성 요청 중' : active ? '생성 단계 보기' : '리포트 다시 생성';
  const download = $('#report-download');
  const preview = $('#report-preview');
  preview.hidden = download.hidden = !latest;
  if (latest) {
    preview.href = reportUrl(latest,'preview');
    download.href = reportUrl(latest,'pdf');
  } else {
    preview.removeAttribute('href');
    download.removeAttribute('href');
  }
  $('#report-options').textContent = latest ? '발행 기록 · 기준일' : '기준일 선택';
  $('#report-options').disabled = !loaded || busy;
  $('#report-progress').hidden = !job && !error && !busy;
  const stage = job?.stage ? ' · ' + job.stage : '';
  $('#report-status').textContent = job ? status[job.state] + stage : busy ? '리포트 생성 요청 중' : error ? '리포트 상태 확인' : '';
  $('#report-message').textContent = [error || job?.message, job?.as_of && ('기준일 ' + job.as_of)].filter(Boolean).join(' · ');
  $('#report-login').hidden = job?.state !== 'waiting_auth';
  const steps = $('#report-steps');
  steps.hidden = !active;
  for (const li of steps.children) {
    if (active?.phase === li.dataset.phase) li.setAttribute('aria-current','step');
    else li.removeAttribute('aria-current');
  }
}
function laterReport(desk, fn, delay) {
  clearTimeout(reportTimer);
  reportTimer = setTimeout(() => { if (desk === reportDesk) fn(desk); }, delay);
}
async function loadReportList(desk) {
  const version = ++desk.version;
  try {
    const list = await request(desk.endpoint);
    if (desk !== reportDesk || version !== desk.version) return;
    Object.assign(desk, { latest: list.latest, active: list.active, failed: list.failed, history: list.history || (list.latest ? [list.latest] : []), loaded: true, error: '' });
    drawReport(desk);
    if (desk.active) laterReport(desk, pollReport, 1500);
  } catch (err) {
    if (desk !== reportDesk || version !== desk.version) return;
    desk.error = err.message;
    drawReport(desk);
    laterReport(desk, loadReportList, 5000);
  }
}
function acceptReport(desk, job) {
  if (desk !== reportDesk) return;
  desk.error = '';
  if (['ready','limited'].includes(job.state)) {
    desk.active = desk.failed = null;
    if (!desk.latest || job.as_of >= desk.latest.as_of) desk.latest = job;
    drawReport(desk);
    if (desk.openWhenReady === job.report_id && !$('#dialog').open) {
      location.assign(reportUrl(job));
      return;
    }
    desk.openWhenReady = null;
    loadReportList(desk);
    return;
  }
  desk.failed = job.state === 'failed' ? job : null;
  desk.active = desk.failed ? null : job;
  drawReport(desk);
  if (desk.active) laterReport(desk, pollReport, job.state === 'waiting_auth' ? 5000 : 1800);
}
async function pollReport(desk) {
  const job = desk.active;
  if (!job) return;
  try {
    const progress = await request(reportUrl(job, ''));
    if (!desk.busy && desk.active === job) acceptReport(desk, progress);
  } catch (err) {
    if (desk !== reportDesk || desk.busy || desk.active !== job) return;
    desk.error = '진행 상태를 다시 확인하고 있습니다. ' + err.message;
    drawReport(desk);
    laterReport(desk, pollReport, 5000);
  }
}
async function generateReport(desk, date, from) {
  if (desk.busy || desk !== reportDesk) return;
  clearTimeout(reportTimer);
  desk.version++;
  desk.busy = true;
  desk.openWhenReady = null;
  desk.error = '';
  drawReport(desk);
  const body = {};
  if (date) body.as_of = date;
  if (from) body.regenerate_from = from.report_id;
  try {
    const job = await request(desk.endpoint, { method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body) });
    if (desk !== reportDesk) return;
    desk.busy = false;
    desk.openWhenReady = job.report_id;
    acceptReport(desk, job);
  } catch (err) {
    if (desk !== reportDesk) return;
    desk.busy = false;
    desk.error = err.message;
    drawReport(desk);
    laterReport(desk, loadReportList, 5000);
  }
}
function viewOrGenerate(regenerate = false) {
  const desk = reportDesk;
  if (!desk) return;
  if (desk.latest && !regenerate) { location.assign(reportUrl(desk.latest)); return; }
  if (desk.active) {
    desk.openWhenReady = desk.active.report_id;
    $('#report-progress').scrollIntoView({block:'nearest'});
  } else if (desk.error) { clearTimeout(reportTimer); loadReportList(desk); }
  else generateReport(desk, desk.failed?.as_of, desk.latest);
}
function reportOptions() {
  const desk = reportDesk;
  const rows = desk.history.map(job => {
    const stamp = job.updated ? new Date(job.updated * 1000).toLocaleString('ko-KR') : '';
    return '<li><div><b>' + safe(job.as_of) + ' 기준</b>' + (stamp ? '<br><small>발행 ' + safe(stamp) + '</small>' : '') +
      '</div><a class="text-action" href="' + safe(reportUrl(job)) + '">리포트 보기</a>' +
      '<a class="text-action" href="' + safe(reportUrl(job,'preview')) + '">PDF 보기</a>' +
      '<a class="text-action" href="' + safe(reportUrl(job,'pdf')) + '" download>다운로드</a></li>';
  }).join('');
  showDialog(desk.ticker + ' 기업 리포트',
    (rows ? '<h3>발행 기록</h3><ul class="report-history">' + rows + '</ul>' : '') +
    '<form class="report-options"><label for="report-date">자료 기준일</label><input id="report-date" type="date">' +
    '<button class="dark-button" type="submit">리포트 생성</button></form><p class="hint">날짜를 비우면 최근 마감 거래일을 사용합니다.</p>', 'report');
  $('.report-options').onsubmit = (ev) => {
    ev.preventDefault();
    const date = $('#report-date').value;
    $('#dialog').close();
    generateReport(desk, date, date ? desk.history.find(job => job.as_of === date) : desk.latest);
  };
}
function resetReports(ticker) {
  clearTimeout(reportTimer);
  reportDesk = ticker ? {ticker, endpoint:api('/reports'), history:[], version:0} : null;
  if (reportDesk) { drawReport(reportDesk); loadReportList(reportDesk); }
}
$('#report-steps').innerHTML = Object.entries(reportPhases).map(([key,name]) => '<li data-phase="' + key + '">' + name + '</li>').join('');
$('#company-report').onclick = () => viewOrGenerate();
$('#report-regenerate').onclick = () => viewOrGenerate(true);
$('#report-options').onclick = reportOptions;
window.addEventListener('pageshow', (ev) => { if (ev.persisted) resetReports(state.ticker); });
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && reportDesk?.loaded && !reportDesk.active && !reportDesk.busy) loadReportList(reportDesk);
});
$('#dialog').addEventListener('click', (e) => {
  if (e.target === $('#dialog')) {
    const r = e.target.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
      e.target.close();
  }
});
function closeMenu() {
  const side = $('.sidebar');
  side.classList.remove('open');
  $('.mobile-menu').setAttribute('aria-expanded', 'false');
}
$('.mobile-menu').onclick = () => {
  const opened = $('.sidebar').classList.toggle('open');
  $('.mobile-menu').setAttribute('aria-expanded', String(opened));
};
function highlight(id) {
  $$('.sidebar nav a').forEach((a) => {
    const on = a.hash === '#' + id;
    a.classList.toggle('active', on);
    if (on) a.setAttribute('aria-current', 'location');
    else a.removeAttribute('aria-current');
  });
}
$$('.sidebar nav a').forEach(
  (a) =>
    (a.onclick = () => {
      closeMenu();
      highlight(a.hash.slice(1));
    }),
);
let scrolling = false;
window.addEventListener(
  'scroll',
  () => {
    if (scrolling) return;
    scrolling = true;
    requestAnimationFrame(() => {
      let id = document.documentElement.dataset.page === 'industry' ? 'industry-overview' : 'company';
      for (const a of $$('.sidebar nav a')) {
        const s = $(a.hash);
        if (!s || !s.getClientRects().length) continue;
        if (s.getBoundingClientRect().top < 120) id = s.id;
      }
      highlight(id);
      scrolling = false;
    });
  },
  { passive: true },
);
function hideSearch() {
  querySequence++;
  state.search = [];
  state.activeIndex = -1;
  $('#suggestions').hidden = true;
  $('#search').setAttribute('aria-expanded', 'false');
  $('#search').removeAttribute('aria-activedescendant');
}
function choose(item) {
  if (!item) return;
  hideSearch();
  $('#search').value = '';
  $('#search').blur();
  const u = new URL(location.href);
  const market = item.resultKind === 'industry';
  u.searchParams.delete(market ? 'ticker' : 'industry');
  u.searchParams.set(market ? 'industry' : 'ticker', market ? item.code : item.ticker);
  u.hash = '';
  history.pushState({}, '', u);
  window.scrollTo(0, 0);
  loadTicker(market ? '' : item.ticker, market ? item.code : '');
}
async function findStocks() {
  const seq = ++querySequence,
    q = $('#search').value.trim();
  if (!q) {
    hideSearch();
    return;
  }
  try {
    const result = await request('/api/search?q=' + encodeURIComponent(q));
    if (seq !== querySequence || document.activeElement !== $('#search')) return;
    const stocks = result.items || [];
    const industries = (result.industries || [])
      .filter((r) => r.code)
      .map((r) => ({ ...r, resultKind: 'industry' }));
    const exact = result.exact || stocks.some(
      (r) => r.ticker?.toLowerCase() === q.toLowerCase() || r.name?.toLowerCase() === q.toLowerCase(),
    );
    state.search = exact ? [...stocks, ...industries] : [...industries, ...stocks];
    state.activeIndex = -1;
    const list = $('#suggestions');
    list.innerHTML = state.search.length
      ? state.search
          .map((r, i) => {
            const market = r.resultKind === 'industry';
            const newGroup = !i || r.resultKind !== state.search[i - 1].resultKind;
            const description = Array.isArray(r.path) ? r.path.join(' › ') : r.path;
            return (
              (newGroup
                ? '<div class="result-group" role="presentation">' +
                  (market ? '업종·제품' : '종목') +
                  '</div>'
                : '') +
              '<button type="button" tabindex="-1" class="suggestion" id="hit-' +
              i +
              '" role="option" aria-selected="false" data-hit="' +
              i +
              '"><strong>' +
              safe(market ? '업종' : r.ticker) +
              '</strong><span>' +
              safe(r.name || r.label || r.code) +
              (market && description && description !== r.name
                ? '<small class="result-path">' + safe(description) + '</small>'
                : '') +
              '</span><small>' +
              safe(
                market
                  ? typeof r.verified_count === 'number'
                    ? '공시 ' + r.verified_count + '곳'
                    : '산업 열기'
                  : [r.exchange, kindName(r.kind)].filter(Boolean).join(' · '),
              ) +
              '</small></button>'
            );
          })
          .join('')
      : '<div class="search-msg">검색 결과가 없습니다.</div>';
    list.hidden = false;
    $('#search').setAttribute('aria-expanded', 'true');
  } catch (e) {
    if (seq === querySequence) toast(e.message);
  }
}
$('#search').onfocus = findStocks;
$('#search').oninput = () => {
  clearTimeout(timerSearch);
  hideSearch();
  timerSearch = setTimeout(findStocks, 120);
};
$('#suggestions').addEventListener('mousedown', (e) => e.preventDefault());
$('#suggestions').onclick = (e) => {
  const el = e.target.closest('[data-hit]');
  if (el) choose(state.search[Number(el.dataset.hit)]);
};
document.addEventListener('pointerdown', (e) => {
  if (!e.target.closest('.search-wrap')) hideSearch();
  if (!e.target.closest('.sidebar')) closeMenu();
});
$('#search').addEventListener('keydown', async (e) => {
  if (e.key === 'Escape') {
    hideSearch();
    return;
  }
  if (e.key === 'Enter') {
    if (e.isComposing) return;
    e.preventDefault();
    clearTimeout(timerSearch);
    const submitted = $('#search').value.trim();
    if (!state.search.length && submitted) await findStocks();
    if (submitted === $('#search').value.trim() && state.search.length) {
      choose(state.search[Math.max(0, state.activeIndex)]);
    }
    return;
  }
  if (!['ArrowUp', 'ArrowDown'].includes(e.key) || !state.search.length) return;
  e.preventDefault();
  if (state.activeIndex < 0 && e.key === 'ArrowUp') state.activeIndex = 0;
  state.activeIndex =
    (state.activeIndex + (e.key === 'ArrowDown' ? 1 : -1) + state.search.length) % state.search.length;
  $$('[data-hit]').forEach((n, i) => n.setAttribute('aria-selected', String(i === state.activeIndex)));
  const active = $('#hit-' + state.activeIndex);
  $('#search').setAttribute('aria-activedescendant', active.id);
  active.scrollIntoView({ block: 'nearest' });
});
$('#search').addEventListener('blur', () =>
  setTimeout(() => {
    if (!document.activeElement?.closest('.search-wrap')) hideSearch();
  }, 120),
);
document.addEventListener('keydown', (e) => {
  if (
    e.key === '/' &&
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    !['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName) &&
    !$('#dialog').open
  ) {
    e.preventDefault();
    $('#search').focus();
  }
});
function companyTitle(c) {
  const raw = String(c.name || c.ticker),
    aliases = {
      LRCX: 'Lam Research',
      NVDA: 'NVIDIA',
      AAPL: 'Apple',
      MSFT: 'Microsoft',
      AMZN: 'Amazon',
      TSLA: 'Tesla',
      GOOG: 'Alphabet',
      GOOGL: 'Alphabet',
      AMAT: 'Applied Materials',
      ASML: 'ASML',
      AMD: 'Advanced Micro Devices',
    };
  return aliases[c.ticker] || raw.split(' - ')[0].replace(/(?:,? (?:Inc\.?|Corporation|Corp\.?))$/i, '');
}
function priceProgress(prices = {}) {
  const labels = {
    queued: 'Yahoo 시세 조회 대기',
    loading: 'Yahoo 시세 조회 중',
    retry: 'Yahoo 시세 재시도 대기',
    error: 'Yahoo 시세 조회 실패',
    off: '자동 시세 조회 꺼짐',
    ready: 'Yahoo 시세 조회 완료',
  };
  let message = prices.status || labels[prices.state] || '시세 상태 확인 중';
  const retryTime = Date.parse(prices.retry_at || '');
  if (prices.state === 'retry' && Number.isFinite(retryTime)) {
    const when = new Intl.DateTimeFormat('ko-KR', {
      timeZone: 'Asia/Seoul',
      month: 'numeric',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hourCycle: 'h23',
    }).format(retryTime);
    message += ' · 재시도 ' + when + ' (한국 시간)';
  }
  if (prices.pending_companions?.length)
    message += ' · 주식 종류별 시세 대기 ' + prices.pending_companions.join(', ');
  return message;
}
function renderQuote(c) {
  const p = c.prices || {},
    q = p.quote;
  const failed = p.state === 'error' || p.refresh_error || state.priceFailures.has(c.ticker);
  const pending = ['queued', 'loading', 'retry'].includes(p.state);
  const cached =
    pending ||
    failed ||
    p.state === 'off' ||
    p.status === 'Yahoo CSV' ||
    state.status?.yahoo_authorized === false;
  let title = '주가',
    value =
      '<div class="price-no">' +
      ({
        queued: '조회 대기',
        loading: '시세 조회 중',
        retry: '재시도 대기',
        error: '시세 조회 실패',
        off: '자동 조회 꺼짐',
      }[p.state] || (failed ? '시세 조회 실패' : '시세 자료 없음')) +
      '</div>',
    info = priceProgress(p);
  if (q && Plots.numeric(q.price)) {
    title = failed && !pending ? '갱신 실패 · 저장된 시세' : cached ? '저장된 시세' : '최근 시세';
    if (!failed && p.price_basis_verified === false && p.history?.length && !String(q.date).includes('T')) title = '저장된 종가';
    const priceDay = String(q.date || '').slice(0, 10);
    const age = Math.floor((Date.now() - Date.parse(priceDay + 'T00:00:00Z')) / 86400000);
    if (age > 0) title += ' · ' + age.toLocaleString('ko-KR') + '일 전';
    value = '<div class="price-num">' + safe(valueText(q.price, 'price', q.currency || 'USD')) + '</div>';
    const change = Plots.numeric(q.change_pct)
      ? (q.change_pct >= 0 ? '+' : '') + Number(q.change_pct).toFixed(2) + '%'
      : '';
    const delta = Plots.numeric(q.change)
      ? (q.change >= 0 ? '+' : '') + Number(q.change).toLocaleString('ko-KR', { maximumFractionDigits: 2 })
      : '';
    const asof = String(q.date || '').includes('T')
      ? new Date(q.date).toLocaleString('ko-KR', { timeZone: 'Asia/Seoul', timeZoneName: 'short' })
      : q.date;
    info = [
      asof,
      delta + (change ? ' (' + change + ')' : ''),
      pending || failed || p.pending_companions?.length ? priceProgress(p) : '',
    ]
      .filter(Boolean)
      .join(' · ');
  } else if (p.listing_quote && Plots.numeric(p.listing_quote.price)) {
    const snapshot = p.listing_quote;
    title = 'Nasdaq 표시 가격';
    value = '<div class="price-num">' + safe(valueText(snapshot.price, 'price', 'USD')) + '</div>';
    const observed = new Date(snapshot.observed_at).toLocaleString('ko-KR', { timeZone: 'Asia/Seoul' });
    info = '자료 조회 ' + observed + ' KST · ' + priceProgress(p);
  } else if (p.trading_from && !p.history?.length) {
    value = '<div class="price-no">첫 시세 확인 대기</div>';
    info = p.trading_from + ' 새 티커 거래 개시';
    if (p.former_quote) {
      const prior = p.former_quote;
      title = '이전 티커 ' + prior.ticker + ' 종가';
      value = '<div class="price-num">' + safe(valueText(prior.price, 'price', 'USD')) + '</div>';
      info = prior.date + ' · ' + info;
    }
  }
  if (p.trading_halt) {
    title = q ? '거래정지 · 정지 전 시세' : '거래정지 · 제공처 참고가';
    if (p.halt_trade) {
      const trade = p.halt_trade;
      title = trade.price_type === 'exchange_last_sale' ? '거래정지 · 마지막 체결가' : '거래정지 · 정지 전 종가';
      value = '<div class="price-num">' + safe(valueText(Number(trade.price), 'price', trade.currency)) + '</div>';
      info = trade.trade_date;
    } else if (!q && !p.listing_quote && p.halt_reference) {
      value = '<div class="price-num">' + safe(valueText(p.halt_reference.price, 'price', 'USD')) + '</div>';
      info = '제공처 기준일 ' + p.halt_reference.date;
    }
    info = [info, p.trading_halt.halt_date + ' 거래정지', p.trading_halt.reason].filter(Boolean).join(' · ');
  }
  const point=priceWindowRows(p).at(-1);
  const priceStats='<div class="quote-stats"><div><span>'+state.priceWindow+'거래일 이동평균</span><b>'+safe(valueText(point?.sma,'price'))+'</b></div>'+
    '<div><span>주가 Z점수</span><b>'+safe(valueText(point?.price_z,'score'))+'</b></div><small>'+
    safe([point?.date && point.date+' 종가 기준',!Plots.numeric(point?.price_z) && priceWindowReason(point),point && p.price_basis_verified===false && '분할조정 여부 미확인'].filter(Boolean).join(' · '))+'</small></div>';
  $('#quote').innerHTML =
    '<p class="price-label">' +
    safe(title) +
    '</p>' +
    value +
    '<div class="price-info">' +
    safe(info) +
    '</div><div class="quote-actions">' +
    (q?.source && q.source !== p.source ? link(q.source,'종가 원자료 ↗') : '') +
    (p.halt_trade?.source ? link(p.halt_trade.source, '가격 원문 ↗') : '') +
    (p.trading_halt?.source ? link(p.trading_halt.source, '거래정지 공시 ↗') : p.former_quote ? link(p.former_quote.source, '이전 티커 시세 ↗') : '') +
    '<button data-do="refresh">↻ 새로고침</button></div>'+priceStats;
  if ($('#settings-price-progress')) $('#settings-price-progress').textContent = priceProgress(p);
}
function renderCompany() {
  const c = state.company;
  if (!c) return;
  const r = c.research || {};
  $('#company-name').textContent = companyTitle(c);
  document.title = companyTitle(c) + ' (' + c.ticker + ') | DRAKOS';
  $('#security-label').innerHTML =
    '<strong>' +
    safe(c.ticker) +
    '</strong><span class="divider"></span><span>' + safe(c.exchange || '') + '</span><span>·</span><span>' +
    safe(kindName(c.kind)) +
    '</span>';
  $('#summary').textContent = r.summary || '회사 소개를 확인할 수 있는 공시와 사업 자료를 수집하고 있습니다.';
  renderQuote(c);
  const classes = r.classification || [],
    segs = c.segments || [],
    body = segs.filter((s) => Plots.numeric(s.pct) && s.pct >= 0),
    period = segs[0]?.period;
  let mix = '확인 가능한 사업부별 매출 비중이 없습니다.';
  if (body.length) {
    mix =
      '<div class="allocation" aria-hidden="true">' +
      body
        .map(
          (s, i) =>
            '<span style="width:' +
            Math.min(100, Number(s.pct)) +
            '%;background:' +
            sectorColors[i % sectorColors.length] +
            '"></span>',
        )
        .join('') +
      '</div><div class="seg-legend">' +
      body
        .map(
          (s, i) =>
            '<span><i style="background:' +
            sectorColors[i % sectorColors.length] +
            '"></i>' +
            safe(s.name) +
            ' ' +
            safe(Plots.compact(s.pct, 1)) +
            '%</span>',
        )
        .join('') +
      ' ' +
      sourceAnchor(body[0]) +
      '</div>';
  }
  const first = classes[0]?.path || classes[0]?.name || '분류 근거 수집 중';
  $('#company-facts').innerHTML =
    '<div><span class="fact-name">세부 업종</span><div class="fact-value">' +
    safe(first) +
    '</div>' +
    (classes.length > 1
      ? '<a class="small-action" href="#markets">전체 ' + classes.length + '개 시장 보기</a>'
      : '') +
    '</div><div class="fact-portfolio"><span class="fact-name">사업 포트폴리오' +
    (period ? ' · ' + safe(period) : '') +
    '</span><div class="fact-value">' +
    mix +
    '</div></div>';
  renderFinancial();
  renderMarkets();
  renderInsiders();
  renderGovernance();
  renderChat();
}
function sortedRows(rows) {
  return (rows || [])
    .filter((r) => Plots.date(r.date))
    .slice()
    .sort((a, b) => a.date.localeCompare(b.date));
}
function withinYears(rows, latest, years) {
  const cutoff = new Date((latest || new Date().toISOString().slice(0, 10)) + 'T00:00:00Z');
  cutoff.setUTCFullYear(cutoff.getUTCFullYear() - years);
  return rows.filter((r) => Date.parse(r.date) > cutoff.getTime());
}
function missingReason(row, key) {
  if(key==='turnover')return '마감 종가 또는 거래량 미확인';
  const prices = state.company?.prices || {};
  const priced = ['per', 'pbr', 'psr', 'market_cap', 'price'].includes(key);
  const reason =
    row?.[key + '_status'] ||
    (priced && key !== 'price' && !Plots.numeric(row?.market_cap) ? row?.valuation_status : '');
  if (reason) {
    if (
      priced &&
      !prices.history?.length &&
      /종가|시세|주가/.test(reason) &&
      ['queued', 'loading', 'error', 'off'].includes(prices.state)
    )
      return priceProgress(prices);
    if (prices.state === 'retry' && priced && /종가|시세|주가/.test(reason))
      return reason + ' · ' + priceProgress(prices);
    return reason;
  }
  if (['per', 'pbr', 'psr'].includes(key)) {
    if (!Plots.numeric(row?.quarter_close))
      return prices.state === 'ready' ? '해당 분기 종가 미확인' : priceProgress(prices);
    return '당시 공개된 배수 계산 자료 미확인';
  }
  if (key === 'price') return prices.state === 'ready' ? '해당 기간의 종가 미확인' : priceProgress(prices);
  return key === 'roic' ? '세후영업이익 또는 평균 투하자본 산출 자료 미확인' : '해당 분기의 공시값 미확인';
}
function metricQualifier(row, key) {
  if (key === 'roic') return row?.roic_status || '';
  if (key === 'pbr') return [row?.valuation_status, row?.pbr_status].filter(Boolean).join(' · ');
  if (['per', 'pbr', 'psr', 'market_cap'].includes(key)) return row?.valuation_status || '';
  return '';
}
function metricBasis(row, key) {
  const field = key + '_fundamentals_';
  if (row?.[field + 'date'] || row?.[field + 'filed'] || row?.[field + 'source'])
    return { date: row[field + 'date'], filed: row[field + 'filed'], source: row[field + 'source'], observed: row[field + 'observed'] };
  return { date: row?.fundamentals_date, filed: row?.fundamentals_filed, source: row?.fundamentals_source, observed: row?.fundamentals_observed };
}
const denominatorNames = { per: '최근 4분기 보통주 귀속 순이익', pbr: '보통주 자본', psr: '최근 4분기 매출' };
function denominatorPeriod(row, key) {
  return {
    reported_annual: '연간 공시액', reported_twelve_months: '공시된 12개월 합계', four_quarters: '4개 분기 합산',
    annual_ytd_bridge: '전년도 연간 + 올해 누적 − 전년 동기 누적',
    yahoo_ttm: 'Yahoo Finance 12개월 합계', yahoo_four_quarters: 'Yahoo Finance 4개 분기 합산',
    yahoo_annual: 'Yahoo Finance 연간 실적', yahoo_balance: 'Yahoo Finance 기말 보통주 자본',
  }[row?.[key + '_method']] || '';
}
function amountAndCurrency(value, currency) {
  return Plots.numeric(value) ? Number(value).toLocaleString('ko-KR', { maximumFractionDigits: 2 }) + ' ' + currency : '미확인';
}
function valuationHeading(key, label, quarter) {
  const company = state.company, current = company.current_valuation;
  const hasClose = Boolean(current?.price_date && Plots.numeric(current.quarter_close));
  const row = current || {};
  const basis = metricBasis(row, key);
  const unit = row[key + '_currency'] || row.currency || quarter?.currency || '';
  const fx = row[key + '_fx'] || row.fx_rate;
  const fxDate = row[key + '_fx_date'] || row.fx_date;
  const fxSource = row[key + '_fx_source'] || row.fx_source;
  const note = !Plots.numeric(row[key]) ? missingReason(row, key) : metricQualifier(row, key);
  const measure = row[key];
  const hasDenominator = Plots.numeric(measure) || Plots.numeric(row[key + '_denominator']) || row[key + '_fundamentals_date'];
  const periodText = !hasDenominator ? '최근 공시 재무 기준일 ' : key === 'pbr' ? '자본 기준일 ' :
    row[key + '_start'] ? '최근 12개월 ' + row[key + '_start'] + ' ~ ' : '최근 12개월 종료일 ';
  $('#metric-title').textContent = [company.ticker, hasClose ? '최신 확인 종가 기준' : '종가 미확인', label].join(' · ');
  $('#metric-value').textContent = key === 'per' && !Plots.numeric(measure) && /negative|loss|적자/i.test(row.per_status || '')
    ? '적자' : valueText(measure, 'multiple');
  $('#metric-date').textContent = [
    row.price_date ? '종가 ' + row.price_date : '',
    Plots.numeric(row.quarter_close) ? valueText(row.quarter_close, 'price', 'USD') : '',
    basis.date ? periodText + basis.date : '',
    basis.filed ? '공시일 ' + basis.filed : '', basis.observed ? 'Yahoo Finance 확인일 ' + basis.observed : '', note,
    row.price_date && row.expected_price_date > row.price_date ? row.expected_price_date + ' 종가 확인 대기' : '',
  ].filter(Boolean).join(' · ');
  const figures = [
    [row.valuation_estimated ? '추정 시가총액' : '시가총액', amountAndCurrency(row.market_cap, 'USD')],
    [[denominatorNames[key], denominatorPeriod(row, key)].filter(Boolean).join(' · '),
      amountAndCurrency(row[key + '_denominator'], unit || '통화 미확인')],
  ];
  if (!Plots.numeric(measure) && Plots.numeric(row.market_cap) && row.valuation_status && row.valuation_status !== note)
    figures.push(['시가총액 산출 기준', row.valuation_status]);
  if (Plots.numeric(row.shares_value))
    figures.push(['발행주식 수', Number(row.shares_value).toLocaleString('ko-KR') + '주' + (row.shares_date ? ' · ' + row.shares_date : '')]);
  if (unit && unit !== 'USD' && Plots.numeric(fx))
    figures.push(['적용 환율' + (fxDate ? ' · ' + fxDate : ''),
      '1 ' + unit + ' = ' + Number(fx).toLocaleString('ko-KR', { maximumSignificantDigits: 8 }) + ' USD']);
  const sources = row[key + '_sources'];
  const filings = Array.isArray(sources) ? [...new Set(sources.map(validURL).filter(Boolean))] : [];
  const filingLinks = urls => urls.map(url => link(url, new URL(url).pathname.split('/').pop() + ' ↗')).join(' · ');
  const review = key === 'per' ? row.per_review : null;
  const reviewDetails = review ? '<details class="evidence"><summary>공시 대조 금액 차이 · ' +
    safe(amountAndCurrency(review.reference, unit)) + '</summary>' + safe(review.method) + ' · ' +
    filingLinks(review.sources.map(validURL).filter(Boolean)) + '</details>' : '';
  let quarterlySum = '';
  if (key === 'per' && Plots.numeric(row.per_quarter_sum) && Plots.numeric(row.per_denominator) &&
      Number(row.per_quarter_sum) !== Number(row.per_denominator)) {
    const comparison = '개별 공시 4분기 단순합 ' + amountAndCurrency(row.per_quarter_sum, unit || '통화 미확인') +
      ' · 같은 종가 기준 PER ' + (Plots.numeric(row.per_quarter_sum_multiple) ? valueText(row.per_quarter_sum_multiple, 'multiple', unit, 2) : '미산정');
    const urls = Array.isArray(row.per_quarter_sources) ? [...new Set(row.per_quarter_sources.map(validURL).filter(Boolean))] : [];
    quarterlySum = urls.length ? '<details class="evidence"><summary>' + safe(comparison) + '</summary>' +
      filingLinks(urls) + '</details>' : '<p>' + safe(comparison) + '</p>';
  }
  $('#valuation-basis').innerHTML = '<dl class="valuation-inputs">' +
    figures.map(([name, value]) => '<div><dt>' + safe(name) + '</dt><dd>' + safe(value) + '</dd></div>').join('') + '</dl>' +
    [key === 'per' ? safe(row.per_basis || '') : '',
      link(basis.source, basis.observed ? 'Yahoo Finance 재무 ↗' : !hasDenominator ? '최근 재무 공시 ↗' : key === 'pbr' ? '자본 공시 ↗' : '실적 공시 ↗'), shareCitations(row),
      fxDate ? link(fxSource, '환율 원문 ↗') : '',
    ].filter(Boolean).join(' · ') +
    (filings.length > 1 ? '<details class="evidence"><summary>분모 산출에 사용한 공시 ' + filings.length +
      '건</summary>' + filingLinks(filings) + '</details>' : '') + quarterlySum + reviewDetails;
  $('#quarter-caption').textContent = [
    '분기 말 ' + label + ' 추이',
    quarter?.date ? '마지막 회계분기 ' + quarter.date : '',
    quarter?.price_date ? '종가 ' + quarter.price_date : '',
    Plots.numeric(quarter?.[key]) ? valueText(quarter[key], 'multiple') : '',
  ].filter(Boolean).join(' · ');
}
function shareCitations(row) {
  const meta = state.company?.metadata || {};
  const issuance = link(
    row?.shares_source,
    '발행주식수' + (row?.shares_date ? ' ' + row.shares_date : '') + ' ↗',
  );
  const classBasis = link(row?.class_basis_source || meta.class_basis_source || meta.valuation_basis?.source, '주식 종류 기준 ↗');
  return [issuance, classBasis].filter(Boolean).join(' · ');
}
function cellNote(note) {
  return note ? '<small class="cell-note">' + safe(note) + '</small>' : '';
}
function currentSeries() {
  const c = state.company,
    m = metrics.find((a) => a[0] === state.key),
    isPrice = m[0] === 'price',
    isWindow = m[0] === 'sma' || m[0] === 'price_z',
    daily = isPrice || isWindow || m[0]==='turnover';
  const financial = sortedRows(c.fundamentals);
  const all=daily ? priceWindowRows() : financial;
  const latest = all.at(-1);
  const currency = daily ? c.prices?.quote?.currency || 'USD' : latest?.currency || 'USD';
  const rows = withinYears(all, latest?.date, state.years).map((r) => {
    const v = isPrice ? r.close : r[m[0]];
    return {
      ...r,
      value:
        Plots.numeric(v) &&
        (!['money', 'price'].includes(m[2]) || isPrice || !r.currency || r.currency === currency)
          ? Number(v)
          : null,
    };
  });
  const quarters = withinYears(financial, latest?.date || financial.at(-1)?.date, state.years);
  return { m, rows, quarters, latest: rows.at(-1), currency, isPrice, isWindow };
}
function reportedTable(company) {
  const availability = company.financial_availability || {};
  const notice = availability.message
    ? '<p>' + safe(availability.message) + ' ' + link(availability.source, availability.source_label + ' ↗') + '</p>' : '';
  const reported = company.reported_results || [];
  return notice + (reported.length
    ? table(['공시기간', '지표', '공시 금액·수량', '제출일 · 원문'], reported.map((r) => [
        safe(r.frequency + ' · ' + (r.start ? r.start + ' ~ ' : '') + r.end),
        safe(r.label),
        safe(Number(r.value).toLocaleString('ko-KR', { maximumFractionDigits: 2 }) + ' ' + (r.currency === 'shares' ? '주' : r.currency)),
        link(r.source, (r.filed || availability.source_label || '원문') + ' ↗'),
      ]))
    : '');
}
function renderFinancial() {
  if (!state.company) return;
  const reportTable = $('#reported-results');
  const reported = reportedTable(state.company);
  reportTable.hidden = !reported;
  reportTable.innerHTML = reported ? '<h3>공시 기준 재무 실적</h3>' + reported : '';
  const { m, rows, quarters, latest, currency, isPrice, isWindow } = currentSeries();
  $('#metric-tabs').innerHTML = metrics
    .map(
      ([key, label]) =>
        '<button aria-pressed="' + (key === state.key) + '" data-metric="' + key + '">' + label + '</button>',
    )
    .join('');
  $('#period-tabs').innerHTML = [1, 3, 5, 10]
    .map(
      (y) => '<button data-years="' + y + '" aria-pressed="' + (y === state.years) + '">' + y + '년</button>',
    )
    .join('');
  const missing = !Plots.numeric(latest?.value) ? (isWindow?priceWindowReason(latest):missingReason(latest, m[0])) : '';
  const multiple = m[2] === 'multiple';
  $('#valuation-basis').hidden = $('#quarter-caption').hidden = !multiple;
  if (multiple) {
    valuationHeading(m[0], m[1], latest);
  } else {
    $('#metric-title').textContent = (isWindow?state.priceWindow+'거래일 ':'')+m[1];
    $('#metric-value').textContent = valueText(latest?.value, m[2], currency);
    $('#metric-date').textContent = [latest?.date ? latest.date + ' 기준' : '', missing || metricQualifier(latest, m[0])]
      .filter(Boolean).join(' · ');
  }
  const basis = metricBasis(latest, m[0]);
  const dailyMarket = isPrice || isWindow || m[0]==='turnover';
  const url = dailyMarket
    ? 'https://finance.yahoo.com/quote/' + encodeURIComponent(state.ticker) + '/history/'
    : m[2] === 'multiple'
      ? basis.source
      : latest?.[m[0] + '_source'] || srcValue(latest);
  const citations = m[2] === 'multiple' ? shareCitations(latest) : '';
  const forward = {
    revenue: 'revenue',
    operating_income: 'operating_income',
    net_income: 'net_income',
    per: 'forward_per',
    pbr: 'forward_pbr',
    psr: 'forward_psr',
  }[m[0]];
  $('#chart-foot').innerHTML =
    '<span>' +
    safe(isPrice ? (state.company.prices?.price_basis_verified===false?'저장된 일별 종가 (USD)':'분할조정 종가 (USD)')+' · 점선 '+state.priceWindow+'거래일 이동평균 · 점은 분기 말 종가' : formulas[m[0]]) +
    (isWindow && state.company.prices?.price_basis_verified===false?' · 분할조정 여부 미확인':'')+
    (citations ? ' · ' + citations : '') +
    '</span><span>' +
    (link(
      url,
      dailyMarket
        ? 'Yahoo Finance ↗'
        : m[0] === 'pbr' && basis.date
          ? '자본 공시 ' + basis.date + ' ↗'
          : 'SEC 공시 ↗',
    ) || (dailyMarket ? 'Yahoo Finance' : 'SEC EDGAR')) +
    '</span>' +
    (forward
      ? '<a href="#outlook" data-work="forward-shortcut" data-id="' +
        forward +
        '">' +
        safe(m[2] === 'multiple' ? '선행 ' + m[1] + ' 보기 ↘' : '애널리스트 ' + m[1] + ' 전망 ↘') +
        '</a>'
      : '');
  Plots.series($('#main-plot'), rows, {
    label: multiple ? '분기 말 ' + m[1] : m[1],
    format: (v, row) =>
      Plots.numeric(v)
        ? [valueText(v, m[2], currency), multiple && row.price_date ? '종가 ' + row.price_date : '',
           metricQualifier(row, m[0])].filter(Boolean).join(' · ')
        : isWindow ? priceWindowReason(row) : missingReason(row, m[0]),
    price: isPrice,
    overlay: isPrice ? state.priceWindow+'거래일 이동평균' : '',
    markers: !isWindow && m[0]!=='turnover',
    maxGapDays: isWindow || m[0]==='turnover' ? 15 : undefined,
    quarterPrices: quarters.filter((q) => Plots.date(q.price_date) && Plots.numeric(q.quarter_close)),
    zero: ['money', 'percent','score'].includes(m[2]),
    emptyMessage: missing || '이 기간에 확인한 ' + m[1] + ' 값이 없습니다.',
  });
}
$('#metric-tabs').onclick = (e) => {
  const b = e.target.closest('[data-metric]');
  if (b) {
    state.key = b.dataset.metric;
    renderFinancial();
    $('#metric-tabs [aria-pressed=true]')?.focus();
  }
};
$('#period-tabs').onclick = (e) => {
  const b = e.target.closest('[data-years]');
  if (b) {
    state.years = Number(b.dataset.years);
    renderFinancial();
    $('#period-tabs [aria-pressed=true]')?.focus();
  }
};
function showFinancialTable() {
  if (!state.company) return;
  const { m, rows, quarters, currency, isPrice, isWindow } = currentSeries();
  if(m[0]==='turnover'){
    const contents=rows.length?table(['거래일','마감 종가 (USD)','추정 거래대금 (USD)'],rows.slice().reverse().map(r=>[
      safe(r.date),safe(valueText(r.close,'price','USD')),safe(Plots.numeric(r.value)?Number(r.value).toLocaleString('ko-KR',{maximumFractionDigits:2}):'미확인')
    ])):emptyMarkup('거래대금 이력이 없습니다.');
    showDialog('일별 거래대금',contents,'financial');
    return;
  }
  const priceUrl = 'https://finance.yahoo.com/quote/' + encodeURIComponent(state.ticker) + '/history/';
  function dailyPrices(){
    return table(['거래일','종가 (USD)',state.priceWindow+'거래일 이동평균 (USD)','주가 Z점수'],rows.slice().reverse().map(r=>[
      safe(r.date),safe(valueText(r.close,'price',currency)),safe(valueText(r.sma,'price',currency)),
      safe(Plots.numeric(r.price_z)?valueText(r.price_z,'score'):priceWindowReason(r))]));
  }
  if (isWindow) {
    showDialog(state.priceWindow+'거래일 '+m[1],rows.length?dailyPrices():emptyMarkup('종가 이력이 없습니다.'),'financial');
    return;
  }
  const withDenominator = m[2] === 'multiple' && quarters.some(r => Plots.numeric(r[m[0] + '_denominator']));
  const headers = [
    '회계분기 말',
    ...(isPrice ? [] : [m[1]]),
    '종가 거래일',
    '분할조정 종가 (USD)',
    '시가총액 (USD)',
    ...(withDenominator ? [denominatorNames[m[0]]] : []),
    m[0] === 'pbr' ? 'PBR 자본 기준일' : '배수용 재무 기준일',
    '출처',
  ];
  const quarterly = quarters
    .slice()
    .reverse()
    .map((r) => {
      const basis = metricBasis(r, m[0]);
      return [
        safe(r.date),
        ...(isPrice
          ? []
          : [
              safe(
                Plots.numeric(r[m[0]])
                  ? valueText(r[m[0]], m[2], r.currency || currency)
                  : missingReason(r, m[0]),
              ) +
                (Plots.numeric(r[m[0]]) && ['roic', 'pbr'].includes(m[0])
                  ? cellNote(r[m[0] + '_status'])
                  : m[0] === 'per' && r.per_review ? cellNote('공시 대조 금액 차이 · ' + amountAndCurrency(r.per_review.reference, r.currency)) +
                    r.per_review.sources.map((url, i) => link(url, '대조 공시 ' + (i + 1) + ' ↗')).join(' · ') : ''),
            ]),
        safe(r.price_date || '미확인'),
        safe(
          Plots.numeric(r.quarter_close)
            ? valueText(r.quarter_close, 'price', 'USD')
            : missingReason(r, 'price'),
        ),
        safe(
          Plots.numeric(r.market_cap)
            ? Number(r.market_cap).toLocaleString('ko-KR', { maximumFractionDigits: 0 })
            : missingReason(r, 'market_cap'),
        ) + (Plots.numeric(r.market_cap) ? cellNote(metricQualifier(r, 'market_cap')) : ''),
        ...(withDenominator ? [safe(amountAndCurrency(r[m[0] + '_denominator'], r.currency || currency)) +
          cellNote(denominatorPeriod(r, m[0]))] : []),
        safe(basis.date || '미확인') + (basis.filed ? cellNote('공시 ' + basis.filed) : ''),
        [
          m[2] === 'multiple'
            ? link(basis.source, m[0] === 'pbr' ? '당시 자본 공시 ↗' : '당시 실적 공시 ↗')
            : sourceAnchor(r),
          shareCitations(r),
          link(priceUrl, 'Yahoo ↗'),
        ]
          .filter(Boolean)
          .join(' · '),
      ];
    });
  const daily =
    isPrice && rows.length
      ? '<details class="evidence"><summary>거래일별 종가 (' +
        rows.length +
        '개)</summary>' +
        dailyPrices() +
        '</details>'
      : '';
  showDialog(
    quarterly.length ? m[1] + ' · 분기별 데이터' : '공시 기준 재무 실적',
    (quarterly.length ? table(headers, quarterly) : reportedTable(state.company) || emptyMarkup('회계분기 자료가 없습니다.')) + daily,
    'financial',
  );
}
$('#financial-table').onclick = showFinancialTable;
function renderMarkets() {
  const r = state.company.research || {},
    classifications = r.classification || [],
    peers = r.peers || [],
    groups = new Map();
  for (const c of classifications) groups.set(c.code || c.name, { ...c, peers: [] });
  for (const p of peers) {
    const key = p.code || p.market;
    if (!groups.has(key)) groups.set(key, { name: p.market, code: p.code, peers: [] });
    groups.get(key).peers.push(p);
  }
  $('#market-content').innerHTML = groups.size
    ? Array.from(groups.values())
        .map(
          (c) =>
            '<div class="graph-group"><div><h3>' +
            Workbench.industryLink(c.code, c.name || c.code) +
            '</h3>' +
            (c.path ? '<p class="graph-path">' + safe(c.path) + '</p>' : '') +
            (c.stage
              ? '<p class="graph-path">' + safe([c.stage, c.date].filter(Boolean).join(' · ')) + '</p>'
              : '') +
            (c.evidence || c.quote || c.detail
              ? '<details class="evidence"><summary>분류 근거</summary><p>' +
                safe(c.evidence || c.detail || '') +
                '</p>' +
                (c.quote ? '<blockquote>' + safe(c.quote) + '</blockquote>' : '') +
                sourceAnchor(c) +
                '</details>'
              : '') +
            '</div><div class="peer-list">' +
            (c.peers.length
              ? c.peers
                  .map(
                    (p) =>
                      '<details><summary>' +
                      safe(p.name) +
                      '<small>' +
                      safe(
                        {
                          same_business_role: '동일 제품·서비스',
                          adjacent_business_role: '인접 제품·서비스',
                          fdic_loan_mix: '은행 대출 구성 비교',
                          spac_redemption: '환매 대상 규모 비교',
                        }[p.relation] || (p.type === 'inferred' ? '제품 기반 후보' : '공시 지목'),
                      ) +
                      '</small></summary><div class="evidence"><p>' +
                      safe(p.evidence || '근거 문단 확인 중') +
                      '</p>' +
                      (p.quote ? '<blockquote>' + safe(p.quote) + '</blockquote>' : '') +
                      (p.other_quote ? '<blockquote>' + safe(p.other_quote) + '</blockquote>' : '') +
                      safe(p.date || '') +
                      ' ' +
                      sourceAnchor(p) +
                      (p.other_url ? ' · ' + link(p.other_url, '경쟁사 근거 ↗') : '') +
                      '</div></details>',
                  )
                  .join('')
              : '<span class="hint">공개 근거로 확인된 경쟁사가 없습니다.</span>') +
            '</div></div>',
        )
        .join('')
    : emptyMarkup('세부 시장과 경쟁 관계를 뒷받침할 공시 자료를 수집하고 있습니다.');
}
function tradeRows() {
  return (state.company?.insiders || []).filter((t) => Plots.date(t.date) && ['P', 'S'].includes(t.code));
}
function insiderQuarters() {
  const now = new Date(),
    start = new Date(Date.UTC(now.getUTCFullYear() - 5, now.getUTCMonth(), now.getUTCDate())),
    end = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()));
  const meta = state.company?.metadata || {};
  const status = meta.insiders_status || '';
  const full = status.startsWith('확인 완료');
  const horizon = full ? String(meta.updated_at || '').slice(0, 10) : meta.insiders_through;
  const pendingAmendment = status.includes('정정 공시');
  const trades = tradeRows();
  const first = meta.insiders_first_filing || trades.map((t) => t.date).sort()[0];
  const groups = new Map();
  for (
    let t = new Date(Date.UTC(start.getUTCFullYear(), Math.floor(start.getUTCMonth() / 3) * 3, 1));
    t <= end;
    t.setUTCMonth(t.getUTCMonth() + 3)
  ) {
    const d = t.toISOString().slice(0, 10),
      key = Plots.quarter(d);
    const closed = new Date(Date.UTC(t.getUTCFullYear(), t.getUTCMonth() + 3, 0));
    const from = new Date(Math.max(t, start)).toISOString().slice(0, 10);
    const through = new Date(Math.min(closed, end)).toISOString().slice(0, 10);
    const covered = Boolean((first ? first <= from : full) && Plots.date(horizon) && through <= horizon);
    groups.set(key, {
      date: d,
      key,
      from,
      through,
      covered,
      confirmed: covered && !pendingAmendment,
      buy: 0,
      sell: 0,
      trades: [],
      valuations: [],
    });
  }
  for (const t of trades) {
    if (Date.parse(t.date) < start.getTime() || Date.parse(t.date) > end.getTime()) continue;
    const g = groups.get(Plots.quarter(t.date));
    if (!g) continue;
    g.trades.push(t);
    if (Plots.numeric(t.amount)) g[t.code === 'P' ? 'buy' : 'sell'] += Math.abs(Number(t.amount));
  }
  for (const r of sortedRows(state.company.fundamentals)) {
    const asof = Plots.date(r.price_date) ? r.price_date : r.date;
    const g = groups.get(Plots.quarter(asof));
    if (!g || asof < g.from || asof > g.through) continue;
    g.valuations.push({ ...r, period: r.date, date: asof });
  }
  return Array.from(groups.values());
}
function tradeTable(rows, confirmed) {
  return rows.length
    ? table(
        ['거래일', '거래자 · 직책', '거래', '주수', '단가 (USD)', '금액 (USD)', '공시'],
        rows
          .slice()
          .sort((a, b) => b.date.localeCompare(a.date))
          .map((t) => [
            safe(t.date),
            safe([t.owner, t.role].filter(Boolean).join(' · ')),
            t.code === 'P' ? '매수' : '매도',
            safe(Plots.numeric(t.shares) ? Number(t.shares).toLocaleString('ko-KR') : '—'),
            safe(Plots.numeric(t.price) ? valueText(t.price, 'price', 'USD').replace(' USD', '') : '미공개'),
            safe(
              Plots.numeric(t.amount)
                ? Math.abs(Number(t.amount)).toLocaleString('ko-KR', { maximumFractionDigits: 2 })
                : '금액 미확인',
            ),
            sourceAnchor(t),
          ]),
      )
    : emptyMarkup(
        confirmed
          ? '해당 기간에 확인된 매수·매도 거래가 없습니다.'
          : '해당 기간에 확인된 거래 자료가 없습니다.',
      );
}
function renderInsiders() {
  const rows = insiderQuarters();
  Plots.insider($('#insider-plot'), rows, (g) =>
    showDialog(
      g.key + ' 내부자 거래',
      '<p class="hint">' +
        safe(g.from) +
        ' ~ ' +
        safe(g.through) +
        ' · ' +
        safe(Plots.coverageText(g)) +
        '</p>' +
        (g.valuations.length
          ? table(
              ['회계분기 말', '가격 기준일', 'PER', 'PSR', '시가총액 산정 근거'],
              g.valuations.map((v) => [
                safe(v.period),
                safe(v.price_date || '미확인'),
                safe(Plots.numeric(v.per) ? valueText(v.per, 'multiple') : missingReason(v, 'per')),
                safe(Plots.numeric(v.psr) ? valueText(v.psr, 'multiple') : missingReason(v, 'psr')),
                safe(v.valuation_status || '미확인') + ' ' + shareCitations(v),
              ]),
            )
          : '') +
        tradeTable(g.trades, g.confirmed),
    ),
  );
  const incomplete = rows.some((r) => !r.covered);
  const missingMultiples = ['per', 'psr']
    .filter((key) => !rows.some((r) => r.valuations.some((v) => Plots.numeric(v[key]))))
    .map((key) => key.toUpperCase());
  $('#trade-detail').innerHTML =
    '<p class="chart-foot"><span>왼쪽 축 · 거래금액 (USD)　오른쪽 축 · 배수 (배)' +
    (missingMultiples.length ? '<br>' + missingMultiples.join('·') + ' 산출 자료 미확인' : '') +
    '</span><span>' +
    (incomplete ? '빗금 · 수집 미완료　' : '') +
    safe(state.company.metadata?.insiders_status || '공시 확인 중') +
    ' · 거래일 기준 달력 분기 · 비파생 주식 P·S · ' +
    link(
      'https://www.sec.gov/data-research/sec-markets-data/insider-transactions-data-sets',
      'SEC 원자료 ↗',
    ) +
    '</span></p>';
}
$('#all-trades').onclick = () => {
  if (!state.company) return;
  const groups = insiderQuarters();
  showDialog(
    '최근 5년 내부자 거래',
    tradeTable(
      groups.flatMap((g) => g.trades),
      groups.every((g) => g.confirmed),
    ),
  );
};
function renderGovernance() {
  const c = state.company,
    g = c.governance || [],
    filings = (c.metadata?.filings || []).filter((v) => validURL(v.url));
  $('#governance-content').innerHTML =
    (g.length
      ? table(
          ['주체', '구분', '지분·의결권 / 공시 내용', '기준일', '공시'],
          g.map((r) => [
            safe(r.name),
            safe(r.role),
            '<div class="wrap">' + safe(r.value) + '</div>',
            safe(r.as_of || '—'),
            sourceAnchor(r),
          ]),
        )
      : emptyMarkup('확인된 주주·이사회 세부 정보가 없습니다.')) +
    (filings.length
      ? '<details class="evidence"><summary>최근 공시 보기</summary>' +
        sourceList(
          filings.slice(0, 12).map((r) => ({ ...r, title: [r.form, r.date].filter(Boolean).join(' · ') })),
        ) +
        '</details>'
      : '');
}
function welcome() {
  const c = state.company;
  return (
    '<p class="chat-welcome">' +
    safe(koNames[c.ticker] || companyTitle(c)) +
    '에 대해서 물어볼 게 있나요?</p><div class="chat-suggestions"><button data-question="제품별로 어떤 회사와 경쟁하나요?">제품별 경쟁사는?</button><button data-question="최근 매출과 영업이익은 어떻게 바뀌었나요?">최근 실적 변화는?</button></div>'
  );
}
function renderChat() {
  if (!state.company) return;
  const list = $('#chat-history'),
    msg = state.messages,
    atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
  list.innerHTML =
    welcome() +
    msg
      .map(
        (m) =>
          '<div class="message"><small>' +
          safe(m.role === 'user' ? '나' : m.mode === 'local' ? '저장된 자료' : '리서치 답변') +
          '</small><p>' +
          safe(m.content || m.answer) +
          '</p>' +
          sourceList(m.sources) +
          '</div>',
      )
      .join('') +
    (state.chatPending.has(state.ticker)
      ? '<div class="message" role="status">답변을 작성하고 있습니다…</div>'
      : '');
  $('#chat-form .send').disabled = state.chatPending.has(state.ticker);
  if (atBottom || state.chatPending.has(state.ticker)) list.scrollTop = list.scrollHeight;
  const codex = state.status?.codex;
  if (state.status?.collection?.total)
    $('.header-tool span:last-child').textContent =
      '미국 주식 ' + Number(state.status.collection.total).toLocaleString('ko-KR') + '개 종목';
  $('#ai-status').textContent = codex?.authenticated
    ? codex.model_verified === false
      ? 'Codex 모델 확인 필요'
      : 'Codex 연결됨'
    : 'Codex 연결 설정';
}
async function loadMessages(ticker, seq) {
  try {
    const result = await request('/api/company/' + encodeURIComponent(ticker) + '/chat');
    if (ticker !== state.ticker || seq !== state.chatRequest || state.chatPending.has(ticker)) return;
    state.messages = Array.isArray(result) ? result : result.messages || [];
    renderChat();
  } catch (e) {
    if (ticker === state.ticker) toast(e.message);
  }
}
$('#chat-history').onclick = (e) => {
  const b = e.target.closest('[data-question]');
  if (b) {
    $('#question').value = b.dataset.question;
    $('#question').focus();
  }
};
$('#question').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $('#chat-form').requestSubmit();
  }
});
$('#chat-form').onsubmit = async (e) => {
  e.preventDefault();
  const ticker = state.ticker,
    question = $('#question').value.trim();
  if (!question || !state.company || state.chatPending.has(ticker)) return;
  const conversation = ++state.chatRequest;
  state.chatPending.add(ticker);
  state.messages.push({ role: 'user', content: question });
  $('#question').value = '';
  renderChat();
  try {
    const result = await request(api('/chat'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question }),
    });
    if (state.ticker === ticker && state.chatRequest === conversation)
      state.messages.push({
        role: 'assistant',
        content: result.answer,
        sources: result.sources,
        mode: result.mode,
      });
  } catch (err) {
    if (state.ticker === ticker && state.chatRequest === conversation) {
      state.messages.pop();
      $('#question').value = question;
      toast(err.message);
    }
  } finally {
    state.chatPending.delete(ticker);
    if (state.ticker === ticker) {
      if (state.chatRequest !== conversation) await loadMessages(ticker, state.chatRequest);
      renderChat();
      $('#chat-history').scrollTop = $('#chat-history').scrollHeight;
    }
  }
};
async function loadStatus() {
  try {
    state.status = await request('/api/status');
    if (state.company) renderQuote(state.company);
    renderChat();
    return state.status;
  } catch {
    return null;
  }
}
async function settings() {
  showDialog('데이터 연결', '<p class="hint">연결 상태를 확인하고 있습니다.</p>', 'settings');
  await loadStatus();
  if (!$('#dialog').open || dialogMode !== 'settings') return;
  const c = state.company || {},
    codex = state.status?.codex || {},
    collection = c.collection || {},
    meta = c.metadata || {},
    universe = state.status?.universe || {};
  const count =
    state.status?.collection?.total ?? universe.count ?? universe.total ?? state.status?.universe_count;
  const note = Array.isArray(meta.notes) ? meta.notes.join(' ') : meta.notes || '';
  const coverage = state.status?.coverage || {};
  const stageNames = { financials: '재무·공시', research: '업종·경쟁사 조사' };
  const stateNames = {
    queued: '대기',
    running: '수집 중',
    partial: '부분 수집',
    done: '완료',
    error: '재시도 대기',
  };
  const jobs = state.status?.collection?.jobs || [];
  const queueRows = Object.entries(stageNames).map(([stage, name]) => {
    const current = collection.stages?.find((s) => s.stage === stage);
    const counts = jobs
      .filter((j) => j.stage === stage)
      .map((j) => (stateNames[j.state] || '확인 중') + ' ' + Number(j.count).toLocaleString('ko-KR'))
      .join(' · ');
    return [
      safe(name),
      safe(current ? stateNames[current.state] || '확인 중' : '대상 미확인'),
      '<div class="wrap">' + safe(counts || '집계 대기') + '</div>',
    ];
  });
  const dates = (c.fundamentals || [])
    .map((f) => f.date)
    .filter(Plots.date)
    .sort();
  const counts = [
    ['재무', coverage.financial_issuers],
    ['기본 업종', coverage.baseline_issuers],
    ['세부 시장·경쟁사 그래프', coverage.research_issuers],
    ['내부자 공시', coverage.insider_issuers],
  ]
    .filter(([, n]) => Number.isInteger(n))
    .map(([label, n]) => label + ' ' + n.toLocaleString('ko-KR') + '개사');
  const authLabel = !state.status
    ? '연결 상태 확인 실패'
    : !codex.available
      ? 'Codex 실행 파일 확인 필요'
      : !codex.authenticated
        ? 'Codex 로그인 대기'
        : codex.model_verified === false
          ? '지정 모델 확인 대기'
          : 'Codex 로그인됨';
  const researchReady = codex.authenticated && codex.model_verified !== false;
  showDialog(
    '데이터 연결',
    '<div class="status-box"><h3>Codex OAuth</h3><p>' +
      safe(authLabel) +
      '</p><p>' +
      safe(codex.model || 'gpt-6.2-sol') +
      ' · ' +
      safe(codex.effort || 'medium') +
      '</p><div class="status-actions">' +
      (codex.authenticated ? '' : '<button class="dark-button" data-do="login">Codex 로그인</button>') +
      '<button class="light-button" data-open="settings">연결 상태 확인</button></div><p id="login-message" aria-live="polite"></p></div>' +
      '<div class="status-box"><h3>Yahoo Finance</h3><p>' +
      '<span id="settings-price-progress">' +
      safe(priceProgress(c.prices)) +
      '</span>' +
      (c.prices?.quote?.date ? ' · 시세 기준 ' + safe(c.prices.quote.date.slice(0, 10)) : '') +
      '</p><div class="status-actions"><button class="light-button" data-do="upload">가격 CSV 가져오기</button><button class="light-button" data-do="refresh">시세 새로고침</button></div></div>' +
      '<div class="status-box"><h3>수집 현황</h3>' +
      (count !== undefined
        ? '<p>검색 가능한 미국 주식 ' + safe(Number(count).toLocaleString('ko-KR')) + '개</p>'
        : '') +
      (counts.length ? '<p>저장된 자료 · ' + safe(counts.join(' / ')) + '</p>' : '') +
      table(['작업', c.ticker || '선택 종목', '전체 기업 작업 수'], queueRows) +
      (!researchReady
        ? '<p>업종·경쟁사 신규 조사는 ' +
          safe(authLabel) +
          ' 상태입니다. 저장된 그래프는 조회할 수 있습니다.</p>'
        : '') +
      '</div><div class="status-box"><h3>' +
      safe(c.ticker || '선택 종목') +
      ' 보유 자료</h3><p>' +
      (dates.length
        ? '재무 ' + dates.length + '개 분기 · ' + safe(dates[0]) + ' ~ ' + safe(dates.at(-1))
        : '재무 분기 자료 미확인') +
      '</p><p>확인한 세부 시장 ' +
      (c.research?.classification?.length || 0) +
      '개 · 경쟁 관계 ' +
      (c.research?.peers?.length || 0) +
      '건</p>' +
      (meta.insiders_through
        ? '<p>내부자 분기 자료 ' +
          safe(meta.insiders_through) +
          '까지' +
          (meta.insiders_snapshot_asof ? ' · 후속 공시 ' + safe(meta.insiders_snapshot_asof) + '까지' : '') +
          '</p>'
        : '') +
      (collection.message ? '<p>' + safe(collection.message) + '</p>' : '') +
      (meta.updated_at ? '<p>최근 갱신 ' + safe(meta.updated_at) + '</p>' : '') +
      (note ? '<p>' + safe(note) + '</p>' : '') +
      '</div>',
    'settings',
  );
}
async function taxonomy() {
  showDialog('세부 업종 분류 기준표', '<p class="hint">기준표를 불러오는 중입니다.</p>', 'taxonomy');
  try {
    if (!state.taxonomy) {
      const result = await request('/api/taxonomy');
      state.taxonomy = result.items || [];
    }
    if (!$('#dialog').open || dialogMode !== 'taxonomy') return;
    showDialog(
      '세부 업종 분류 기준표',
      '<div class="dialog-tools"><input type="search" id="tax-search" aria-label="분류명·제품 검색" placeholder="분류명, 공정, 제품으로 검색"><a class="light-button" href="/api/taxonomy.csv" download>CSV 받기</a></div>' +
        (state.taxonomy.some((r) => typeof r.verified_count === 'number')
          ? '<label class="tax-verified"><input type="checkbox" id="tax-verified"> 공시로 확인한 참여 기업이 있는 업종</label>'
          : '') +
        '<div id="tax-results"></div>',
      'taxonomy',
    );
    $('#tax-search').oninput = drawTax;
    if ($('#tax-verified')) $('#tax-verified').onchange = drawTax;
    drawTax();
  } catch (e) {
    if (dialogMode === 'taxonomy') showDialog('세부 업종 분류 기준표', emptyMarkup(e.message), 'taxonomy');
  }
}
function drawTax() {
  const q = $('#tax-search').value.trim().toLowerCase();
  const items = state.taxonomy.filter(
    (r) =>
      (!$('#tax-verified')?.checked || r.verified_count > 0) &&
      Object.values(r).some((v) =>
        String(v || '')
          .toLowerCase()
          .includes(q),
      ),
  );
  $('#tax-results').innerHTML =
    '<p class="hint">' +
    items.length.toLocaleString('ko-KR') +
    '개 분류</p>' +
    items
      .map(
        (r) =>
          '<details class="tax-item"><summary>' +
          safe(r.name_ko) +
          ' <small>' +
          safe(r.name_en) +
          ' · ' +
          safe(r.code) +
          (typeof r.verified_count === 'number' ? ' · 공시 ' + safe(r.verified_count) + '곳' : '') +
          '</small></summary><dl>' +
          [
            ['상위 분류', r.parent],
            ['정의', r.definition],
            ['포함 기준', r.inclusion],
            ['제외 기준', r.exclusion],
            ['대표 제품', r.examples],
            ['판단 근거', r.basis],
          ]
            .filter((x) => x[1])
            .map(
              ([k, v]) =>
                '<dt>' + k + '</dt><dd>' + (validURL(v) ? link(v, '기준 자료 ↗') : safe(v)) + '</dd>',
            )
            .join('') +
          '</dl>' +
          Workbench.industryLink(r.code, '산업 리서치 열기') +
          '</details>',
      )
      .join('');
}
document.addEventListener('click', async (e) => {
  const opener = e.target.closest('[data-open]');
  if (opener) {
    closeMenu();
    if (opener.dataset.open === 'settings' && !state.ticker) Workbench.coverage();
    else if (opener.dataset.open === 'settings') settings();
    else taxonomy();
    return;
  }
  const b = e.target.closest('[data-do]');
  if (!b) return;
  const action = b.dataset.do;
  if (action === 'upload') {
    if (!state.company) return;
    $('#file-input').dataset.ticker = state.ticker;
    $('#file-input').click();
    return;
  }
  if (action === 'login') {
    b.disabled = true;
    try {
      const result = await request('/api/login', { method: 'POST' });
      const p = $('#login-message');
      if (p) p.innerHTML = safe(result.message || '') + ' ' + link(result.url, '브라우저에서 로그인 ↗');
    } catch (err) {
      toast(err.message);
    } finally {
      b.disabled = false;
    }
    return;
  }
  if (action === 'refresh' && state.company) {
    b.disabled = true;
    const ticker = state.ticker;
    const seq = ++state.request;
    clearTimeout(timerPoll);
    try {
      const res = await request(api('/refresh'), { method: 'POST' });
      if (ticker === state.ticker && seq === state.request) {
        if (res.prices) {
          applySnapshot(res);
        } else await reloadCompany(true);
        toast(res.prices?.status || res.message || '가격 데이터 상태를 다시 확인했습니다.');
      }
    } catch (err) {
      if (ticker === state.ticker && seq === state.request) {
        state.priceFailures.add(ticker);
        renderQuote(state.company);
        toast(err.message);
      }
    } finally {
      b.disabled = false;
      if (ticker === state.ticker) schedulePoll();
    }
  }
});
$('#file-input').onchange = async (e) => {
  const el = e.target,
    file = el.files?.[0],
    ticker = el.dataset.ticker;
  if (!file || !ticker) return;
  try {
    if (file.size > 4 * 1024 * 1024) throw new Error('4MB 이하의 Yahoo 가격 CSV를 선택하세요.');
    await request('/api/company/' + encodeURIComponent(ticker) + '/prices', {
      method: 'POST',
      headers: { 'Content-Type': 'text/csv' },
      body: file,
    });
    state.priceFailures.delete(ticker);
    if (ticker === state.ticker) {
      await reloadCompany(true);
      if (dialogMode === 'settings' && $('#dialog').open) settings();
    }
    toast(ticker + ' 가격 CSV를 가져왔습니다.');
  } catch (err) {
    toast(err.message);
  } finally {
    el.value = '';
  }
};
function resetView() {
  const boxes = [
    '#company-facts',
    '#metric-tabs',
    '#period-tabs',
    '#metric-value',
    '#metric-title',
    '#metric-date',
    '#valuation-basis',
    '#quarter-caption',
    '#chart-foot',
    '#main-plot',
    '#market-content',
    '#insider-plot',
    '#trade-detail',
    '#governance-content',
    '#chat-history',
    '#quote',
    '#security-label',
  ];
  for (const sel of boxes) $(sel).replaceChildren();
  $('#valuation-basis').hidden = $('#quarter-caption').hidden = true;
  $('#company-name').textContent = state.ticker;
  $('#summary').textContent = '종목 정보를 불러오는 중입니다.';
  $('#question').value = '';
  $('#chat-form .send').disabled = true;
}
function schedulePoll() {
  clearTimeout(timerPoll);
  if (!state.company || !state.ticker) return;
  const prices = state.company.prices || {};
  const collection = state.company?.collection || {},
    phase = [collection.status, ...(collection.stages || []).map((row) => row.state)].join(' ');
  let delay = Infinity;
  if (/pending|queued|running|collecting|processing|syncing|priority|backfill/i.test(phase)) delay = 5500;
  if (prices.state === 'loading' || prices.state === 'queued' || prices.pending_companions?.length)
    delay = Math.min(delay, 1800);
  if (prices.state === 'retry') {
    const retry = Date.parse(prices.retry_at || '') - Date.now();
    delay = Math.min(delay, Number.isFinite(retry) ? Math.min(60000, Math.max(1800, retry + 300)) : 5000);
  }
  if (Number.isFinite(delay)) timerPoll = setTimeout(() => reloadCompany(true), delay);
}
function applySnapshot(c) {
  const previous = state.company;
  state.company = c;
  if (c.prices?.refresh_error || c.prices?.state === 'error') state.priceFailures.add(c.ticker);
  else if (c.prices?.state === 'ready') state.priceFailures.delete(c.ticker);
  const changed = (key) => JSON.stringify(previous?.[key]) !== JSON.stringify(c[key]);
  Workbench.pricesChanged(previous?.prices, c.prices);
  if (!previous || changed('shareholder')) Workbench.shareholder(c.shareholder);
  if (!previous || ['ticker', 'name', 'kind', 'exchange', 'research', 'segments', 'governance'].some(changed))
    renderCompany();
  else {
    const priceChanged = changed('prices'),
      marketChanged = changed('fundamentals') || changed('metadata') || changed('reported_results') || changed('financial_availability');
    if (priceChanged) {renderQuote(c);showHistoricalPriceWindow();}
    if (priceChanged || marketChanged || changed('current_valuation')) renderFinancial();
    if (marketChanged || changed('insiders')) renderInsiders();
    if (marketChanged) renderGovernance();
  }
  if ($('#dialog').open && dialogMode === 'financial' && (changed('prices') || changed('fundamentals')))
    showFinancialTable();
}
async function reloadCompany(cached = false) {
  const ticker = state.ticker,
    seq = ++state.request;
  try {
    const c = await request(api(cached ? '?cached=1' : ''));
    if (seq !== state.request || ticker !== state.ticker) return;
    applySnapshot(c);
    notice('');
    schedulePoll();
  } catch (err) {
    if (ticker === state.ticker && seq === state.request) {
      notice(err.message);
      if (!state.company) {
        $('#summary').textContent = '다른 종목을 검색하거나 연결 상태를 확인하세요.';
      }
      if (cached && state.company) schedulePoll();
    }
  }
}
function loadTicker(ticker, industry = '') {
  clearTimeout(timerPoll);
  clearTimeout(timerSearch);
  hideSearch();
  state.ticker = ticker;
  resetReports(ticker);
  state.company = null;
  state.key = 'revenue';
  state.years = 10;
  state.messages = [];
  state.request++;
  state.chatRequest++;
  document.documentElement.dataset.page = ticker ? 'detail' : industry ? 'industry' : 'landing';
  document.title = ticker ? ticker + ' | DRAKOS' : 'DRAKOS';
  $('#search').value = '';
  $('#toast').hidden = true;
  closeMenu();
  if ($('#dialog').open) $('#dialog').close();
  Workbench.open(ticker, industry);
  $('.skip').href = industry ? '#industry-overview' : '#company';
  if (industry) highlight('industry-overview');
  if (!ticker) return;
  highlight('company');
  resetView();
  notice('');
  reloadCompany();
  loadMessages(ticker, state.chatRequest);
  if (!state.status) loadStatus();
}
function locationTicker() {
  const t = new URL(location.href).searchParams.get('ticker')?.trim().toUpperCase();
  return t || '';
}
window.addEventListener('popstate', () => {
  const t = locationTicker();
  const industry = !t && (new URL(location.href).searchParams.get('industry') || '');
  if (t !== state.ticker || (industry || '') !== Workbench.industryCode()) loadTicker(t, industry);
});
let resizeTimer;
window.addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    if (state.company) {
      renderFinancial();
      renderInsiders();
    }
  }, 120);
});
loadTicker(
  locationTicker(),
  locationTicker() ? '' : new URL(location.href).searchParams.get('industry') || '',
);
