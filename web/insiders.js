'use strict';
const PERIODS = { '1d': '1일', '1w': '1주', '1m': '1달', '3m': '3달', '6m': '6달', '1y': '1년' };
const SIDE = { buy: '매수', sell: '매도' };
const BASIS = { relative: '시총 대비', absolute: '절대 금액' };
const PAGE = 25;
let meta = null;
const sections = [];

const windowText = (period) => {
  const w = meta && meta.windows[period];
  return w ? (w[0] === w[1] ? w[0] : w[0] + ' ~ ' + w[1]) : '';
};
const other = (side) => (side === 'buy' ? 'sell' : 'buy');

/* ----- cells ---------------------------------------------------------------------------------- */
const stockCell = (r) => cell(h('div', { class: 'cell-stock' }, stockLink(r.ticker, r.name)), 'l');
const capCell = (r) => cell(r.cap ? money(r.cap) : '미확인', 'hide-sm' + (r.cap ? '' : ' muted'));
const absCell = (value, key, peak, cls = '') => (key
  ? cell(h('div', null, money(value), meter(value, peak)), 'key')
  : cell(value ? money(value) : '–', cls));
const relCell = (value, key, peak) => (key
  ? cell(h('div', null, percent(value), meter(value, peak)), 'key')
  : cell(percent(value)));

function personCell(person, cls = 'l hide-sm') {
  if (!person) return cell('–', cls);
  const text = person.owner + (person.role ? ' · ' + person.role : '') + (person.people > 1 ? ' 외 ' + (person.people - 1) + '명' : '');
  return cell(h('span', { class: 'person', title: text + ' · ' + money(person.amount) }, text), cls);
}

/* ----- table layouts ---------------------------------------------------------------------------- */
const specs = {
  ranking(s) {
    const f = s.side, o = other(f), rel = f + '_rel', byRel = s.basis === 'relative';
    return {
      peak: byRel ? rel : f,
      head: [['순위', 'rank'], ['종목', 'l'], ['시가총액', 'hide-sm'], SIDE[f] + ' 시총 대비', SIDE[f] + '액', [SIDE[o] + '액', 'hide-sm'], ['거래 건수', 'hide-sm'],
        ['최대 ' + SIDE[f] + '자', 'l hide-sm'], ['최근 ' + SIDE[f] + '일', 'hide-sm']],
      cells: (r, i, peak) => [cell(i + 1, 'rank'), stockCell(r), capCell(r), relCell(r[rel], byRel, peak), absCell(r[f], !byRel, peak),
        absCell(r[o], false, 0, 'hide-sm'), cell(r[f + 's'], 'hide-sm'), personCell(r[f === 'buy' ? 'buyer' : 'seller']), cell(r['last_' + f] || '–', 'hide-sm')],
    };
  },
  reversal(s) {
    const byRel = s.basis === 'relative';
    return {
      peak: byRel ? 'buy_rel' : 'buy',
      head: [['순위', 'rank'], ['종목', 'l'], ['시가총액', 'hide-sm'], '매수 시총 대비', '매수액', '직전 매도액', ['직전 매도일', 'hide-sm'], '매수 ÷ 매도', ['최대 매수자', 'l hide-sm']],
      cells: (r, i, peak) => [cell(i + 1, 'rank'), stockCell(r), capCell(r), relCell(r.buy_rel, byRel, peak), absCell(r.buy, !byRel, peak),
        absCell(r.last_sale, false), cell(r.last_sale_date, 'hide-sm'), cell(h('span', null, h('span', { class: 'times' }, '×'), r.multiple >= 10 ? Math.round(r.multiple).toLocaleString('en-US') : r.multiple.toFixed(1))),
        personCell(r.buyer)],
    };
  },
  first(s) {
    const byRel = s.basis === 'relative';
    return {
      peak: byRel ? 'buy_rel' : 'buy',
      head: [['순위', 'rank'], ['종목', 'l'], ['시가총액', 'hide-sm'], '매수 시총 대비', '매수액', ['거래 건수', 'hide-sm'], ['최대 매수자', 'l hide-sm'], ['최근 매수일', 'hide-sm']],
      cells: (r, i, peak) => [cell(i + 1, 'rank'), stockCell(r), capCell(r), relCell(r.buy_rel, byRel, peak), absCell(r.buy, !byRel, peak),
        cell(r.buys, 'hide-sm'), personCell(r.buyer), cell(r.last_buy || '–', 'hide-sm')],
    };
  },
  sectors(s) {
    const f = s.side, o = other(f), byRel = s.basis === 'relative';
    return {
      peak: byRel ? 'rel' : 'absolute',
      head: [['순위', 'rank'], ['SEC 업종', 'l'], ['종목 수', 'hide-sm'], [SIDE[f] + ' 종목', 'hide-sm'], '종목 평균 ' + SIDE[f] + ' 시총 대비', SIDE[f] + '액 합계', ['반대 ' + SIDE[o] + '액', 'hide-sm'], ['시총 확인', 'hide-sm']],
      cells: (r, i, peak, ctx) => [cell(i + 1, 'rank'),
        cell(h('div', { class: 'cell-sector' }, h('button', { type: 'button', 'aria-expanded': 'false', onclick: () => ctx.open(r.sic) },
          h('b', null, r.name), h('span', null, 'SIC ' + r.sic))), 'l'),
        cell(r.stocks, 'hide-sm'), cell(r.active, 'hide-sm'), relCell(r.rel, byRel, peak), absCell(r.absolute, !byRel, peak), cell(r.other ? money(r.other) : '–', 'hide-sm'),
        cell(r.capped + ' / ' + r.stocks, 'hide-sm')],
    };
  },
};

/* ----- one table section ------------------------------------------------------------------------ */
function createSection(cfg) {
  const state = { period: cfg.period, side: 'buy', basis: 'relative' };
  const view = { data: null, shown: PAGE, open: '', detail: null, onlyActive: true };
  let seq = 0, detailSeq = 0;

  const title = h('h2', { id: cfg.id + '-title' });
  const note = h('p');
  const info = h('p', { class: 'small section-info', role: 'status' });
  const body = h('div');
  const root = h('section', { class: 'board-section', id: cfg.id, 'aria-labelledby': cfg.id + '-title' },
    h('div', { class: 'section-head' }, h('div', null, title, note)));

  const periodControl = segmented('기간', cfg.periods.map((k) => [k, PERIODS[k]]), state.period, (k) => { state.period = k; reload(); });
  const group = h('div', { class: 'group' });
  if (cfg.sides) group.append(segmented('매수 또는 매도', Object.entries(SIDE), state.side, (k) => { state.side = k; reload(); }).element);
  group.append(segmented('순위 기준', Object.entries(BASIS), state.basis, (k) => { state.basis = k; reload(); }).element);
  root.append(h('div', { class: 'toolbar' }, periodControl.element, group), info, body);

  const detailHost = h('div', { class: 'detail', tabindex: '-1' });
  const detailRow = h('tr', { class: 'detail-row' }, h('td', { colspan: 8 }, detailHost));

  function infoText(d) {
    const parts = [];
    if (cfg.window !== false && windowText(state.period)) parts.push('공시 접수 ' + windowText(state.period));
    if (cfg.quiet && d.quiet_from) parts.push(d.quiet_from + ' 이후 1년간 매수 신고 없음');
    if (d.total != null) parts.push(d.total > d.rows.length ? d.total + '개 중 상위 ' + d.rows.length + '개' : d.total + '개');
    if (d.hidden) parts.push('종목 ' + d.min_stocks + '개 미만 업종 ' + d.hidden + '개 제외');
    if (state.basis === 'relative' && cfg.relNote) parts.push(cfg.relNote);
    return parts.join('  ·  ');
  }

  function draw() {
    const d = view.data;
    title.textContent = cfg.title(state);
    note.textContent = cfg.note(state);
    info.textContent = infoText(d);
    if (!d.rows.length) {
      body.replaceChildren(h('p', { class: 'empty' }, cfg.empty));
      return;
    }
    const spec = specs[cfg.kind](state);
    const peak = d.rows[0][spec.peak];
    const ctx = { open: toggle };
    const table = h('table', { class: 'data' });
    table.append(header(spec.head));
    const tbody = h('tbody');
    d.rows.slice(0, view.shown).forEach((r, i) => {
      const tr = h('tr', cfg.drill ? { 'data-key': r.sic } : null);
      tr.append(...spec.cells(r, i, peak, ctx));
      tbody.append(tr);
    });
    table.append(tbody);
    const parts = [h('div', { class: 'table-wrap ' + (state.side === 'sell' && cfg.sides ? 'is-sell' : 'is-buy') }, table)];
    if (d.rows.length > view.shown) {
      parts.push(h('div', { class: 'more' }, h('button', {
        type: 'button', class: 'btn ghost',
        onclick: () => { view.shown += PAGE; draw(); },
      }, '더 보기 (' + Math.min(view.shown, d.rows.length) + ' / ' + d.rows.length + ')')));
    }
    body.replaceChildren(...parts);
    if (cfg.drill) place();
  }

  async function reload() {
    const mine = ++seq;
    title.textContent = cfg.title(state);
    note.textContent = cfg.note(state);
    body.classList.add('is-loading');
    body.setAttribute('aria-busy', 'true');
    if (!view.data) {
      body.replaceChildren(h('div', { class: 'skeleton', 'aria-hidden': 'true' }));
      info.textContent = '내부자 거래 자료를 불러오는 중입니다. 처음 한 번은 잠시 걸릴 수 있습니다.';
    }
    try {
      const d = await getJSON(cfg.url(state));
      if (mine !== seq) return;
      view.data = d;
      view.shown = PAGE;
      draw();
      if (cfg.drill && view.open) loadDetail();
    } catch (e) {
      if (mine !== seq) return;
      info.textContent = '';
      body.replaceChildren(h('p', { class: 'notice', role: 'alert' }, e.message + ' ',
        h('button', { type: 'button', class: 'link-btn', onclick: reload }, '다시 시도')));
    } finally {
      if (mine === seq) {
        body.classList.remove('is-loading');
        body.removeAttribute('aria-busy');
      }
    }
  }

  /* ----- sector drill-down: the sector's stocks, each linking to its stock page --------------------- */
  function place() {
    const row = view.open && body.querySelector('tr[data-key="' + CSS.escape(view.open) + '"]');
    if (row) { row.after(detailRow); fitDetail(detailHost); } else detailRow.remove();
    for (const tr of body.querySelectorAll('tr[data-key]')) {
      const open = tr.dataset.key === view.open;
      tr.classList.toggle('is-open', open);
      tr.querySelector('button')?.setAttribute('aria-expanded', String(open));
    }
  }

  function toggle(sic) {
    view.open = view.open === sic ? '' : sic;
    view.detail = null;
    place();
    if (!view.open) return;
    loadDetail().then(() => {
      if (view.open !== sic) return;
      detailRow.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      detailHost.focus({ preventScroll: true });
    });
  }

  async function loadDetail() {
    const sic = view.open, mine = ++detailSeq;
    if (!view.detail) detailHost.replaceChildren(h('p', { class: 'small' }, '종목을 불러오는 중입니다.'));
    try {
      const d = await getJSON('/api/insiders/sectors/' + encodeURIComponent(sic) + '?period=' + state.period + '&side=' + state.side + '&basis=' + state.basis);
      if (mine !== detailSeq || sic !== view.open) return;
      view.detail = d;
      drawDetail();
    } catch (e) {
      if (mine === detailSeq) detailHost.replaceChildren(h('p', { class: 'notice', role: 'alert' }, e.message));
    }
  }

  function drawDetail() {
    const d = view.detail, f = state.side, o = other(f), rel = f + '_rel', byRel = state.basis === 'relative';
    const rows = view.onlyActive ? d.rows.filter((r) => r[f] > 0) : d.rows;
    const peak = rows.length ? rows[0][byRel ? rel : f] || 0 : 0;
    const table = h('table', { class: 'data' });
    table.append(header([['순위', 'rank'], ['종목', 'l'], ['시가총액', 'hide-sm'], SIDE[f] + ' 시총 대비', SIDE[f] + '액', [SIDE[o] + '액', 'hide-sm'],
      ['최대 ' + SIDE[f] + '자', 'l hide-sm'], ['최근 ' + SIDE[f] + '일', 'hide-sm']]));
    const tbody = h('tbody');
    rows.forEach((r, i) => tbody.append(h('tr', null, cell(i + 1, 'rank'), stockCell(r), capCell(r), relCell(r[rel], byRel, peak),
      absCell(r[f], !byRel, peak), absCell(r[o], false, 0, 'hide-sm'), personCell(r[f === 'buy' ? 'buyer' : 'seller']), cell(r['last_' + f] || '–', 'hide-sm'))));
    table.append(tbody);
    const only = h('input', { type: 'checkbox' });
    only.checked = view.onlyActive;
    only.addEventListener('change', () => { view.onlyActive = only.checked; drawDetail(); });
    detailHost.replaceChildren(
      h('div', { class: 'detail-head' },
        h('div', null, h('h2', null, d.name), h('p', { class: 'small' }, 'SIC ' + d.sic + ' · ' + PERIODS[state.period] + ' · ' + SIDE[f] + ' ' + (byRel ? '시총 대비' : '절대 금액') + ' 순')),
        h('button', { type: 'button', class: 'link-btn', onclick: () => toggle(d.sic) }, '접기')),
      h('dl', { class: 'facts' },
        h('div', null, h('dt', null, '소속 종목'), h('dd', null, d.stocks + '개')),
        h('div', null, h('dt', null, SIDE[f] + ' 거래가 있는 종목'), h('dd', null, d.active + '개'))),
      h('div', { class: 'detail-tools' }, h('label', { class: 'switch' }, only, SIDE[f] + ' 거래가 있는 종목만 보기'),
        h('span', { class: 'small' }, rows.length + '개 종목' + (byRel ? ' · 시가총액을 확인하지 못한 종목은 맨 뒤' : ''))),
      rows.length
        ? h('div', { class: 'table-wrap ' + (f === 'sell' ? 'is-sell' : 'is-buy') }, table)
        : h('p', { class: 'empty' }, '이 기간에는 ' + SIDE[f] + ' 거래가 없습니다.'));
  }

  const api = { root, reload, refresh: () => view.data && draw() };
  sections.push(api);
  return api;
}

/* ----- page ------------------------------------------------------------------------------------- */
function query(state, extra = {}) {
  const q = new URLSearchParams({ period: state.period, basis: state.basis, ...extra });
  return q.toString();
}

const configs = [
  {
    id: 'ranking', kind: 'ranking', period: '1m', sides: true, periods: ['1d', '1w', '1m', '3m', '6m', '1y'],
    title: (s) => '시가총액 대비 내부자 ' + SIDE[s.side] + ' 순위',
    note: (s) => (s.basis === 'relative'
      ? '거래액을 현재 시가총액으로 나눈 비율이 큰 종목부터 보여줍니다. 시가총액을 확인한 종목만 포함합니다.'
      : '거래액이 큰 종목부터 보여줍니다. 시가총액을 확인하지 못한 종목도 포함합니다.'),
    url: (s) => '/api/insiders/ranking?' + query(s, { side: s.side }),
    empty: '이 기간에는 해당하는 신고가 없습니다.',
  },
  {
    id: 'reversal', kind: 'reversal', period: '1m', periods: ['1d', '1w', '1m', '3m'],
    title: () => '직전 매도보다 큰 내부자 매수',
    note: () => '기간 안의 매수 합계가 그 종목의 가장 최근 매도일 매도 합계보다 큰 종목만 남겼습니다.',
    url: (s) => '/api/insiders/reversal?' + query(s),
    empty: '이 기간에는 직전 매도보다 많이 매수한 종목이 없습니다.',
  },
  {
    id: 'first', kind: 'first', period: '1m', periods: ['1d', '1w', '1m', '3m', '6m'], quiet: true,
    title: () => '1년 만의 첫 내부자 매수',
    note: () => '기간 시작 전 1년 동안 매수 신고가 없다가 이번에 처음 매수한 종목입니다. 공시 이력이 1년이 안 된 종목은 뺐습니다.',
    url: (s) => '/api/insiders/first-buy?' + query(s),
    empty: '이 기간에는 해당하는 종목이 없습니다.',
  },
  {
    id: 'sectors', kind: 'sectors', period: '3m', sides: true, drill: true, periods: ['1d', '1w', '1m', '3m', '6m', '1y'],
    title: (s) => 'SEC 업종별 내부자 ' + SIDE[s.side],
    note: (s) => '업종에 속한 모든 종목의 ' + SIDE[s.side] + '을 모아 종목 평균 시총 대비 비율과 절대 금액으로 비교합니다. 업종을 누르면 소속 종목이 펼쳐집니다.',
    url: (s) => '/api/insiders/sectors?' + query(s, { side: s.side }),
    empty: '이 기간에는 해당하는 업종이 없습니다.',
    relNote: '평균에는 거래가 없는 종목도 0으로 포함',
  },
];

function describe(m) {
  const target = document.getElementById('formula');
  const reasons = Object.entries(m.excluded || {}).filter(([, n]) => n > 0);
  const lines = [
    '대상은 SEC Form 4에 신고된 공개시장 매수(코드 P)와 매도(코드 S)입니다. 옵션 행사, 주식 부여, 세금 원천징수, 증여, 파생증권 거래는 매수에서 빠집니다. 옵션을 행사한 뒤 시장에 판 주식은 매도로 셉니다.',
    '기간은 공시를 접수한 날을 기준으로 하며, 끝나는 날은 접수가 충분히 모인 가장 최근 날인 ' + m.asof + '입니다. 1일은 그날 하루, 1주는 7일, 1달부터 1년까지는 달력 기준입니다.',
    '시총 대비는 기간 안의 거래액 합계를 현재 시가총액으로 나눈 값입니다. 시가총액을 확인한 종목은 ' + m.capped.toLocaleString('ko-KR') + '개로, 전체 ' + m.issuers.toLocaleString('ko-KR') +
      '개 중 일부라서 시총 대비 순위에는 이 종목들만 들어갑니다. 절대 금액 순위는 전체 종목을 대상으로 합니다.',
    '직전 매도보다 큰 매수는 종목별로 가장 최근 매도일의 매도 합계를 구해, 기간 안의 매수 합계가 그보다 클 때만 남깁니다. 1년 만의 첫 매수는 기간 시작 직전 365일 동안 매수 신고가 없는 종목입니다.',
    'SEC 업종은 SIC 분류를 따르며 소속 종목이 ' + m.min_sector_stocks + '개 이상인 업종만 보여줍니다. 종목 평균은 시가총액을 확인한 종목의 비율을 단순 평균한 값이고, 거래가 없는 종목은 0으로 계산합니다.',
  ];
  if (reasons.length) {
    lines.push('신고 오류로 보이는 거래는 계산에서 뺐습니다: ' + reasons.map(([k, n]) => k + ' ' + n.toLocaleString('ko-KR') + '건').join(', ') + '.');
  }
  target.replaceChildren(...lines.map((text) => h('p', null, text)));
}

const host = document.getElementById('sections');
for (const cfg of configs) {
  const section = createSection(cfg);
  host.append(section.root);
  section.reload();
}
getJSON('/api/insiders/meta').then((m) => {
  meta = m;
  document.getElementById('asof').textContent = '기준일 ' + m.asof + ' · 공시 접수일 기준';
  describe(m);
  sections.forEach((s) => s.refresh());
}).catch((e) => {
  document.getElementById('asof').textContent = e.message;
});
