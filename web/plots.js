'use strict';
// All series use an explicit dated domain so missing quarters keep their place.
const Plots = (() => {
  const ns = 'http://www.w3.org/2000/svg';
  let chartSequence = 0;
  const day = 86400000;
  const numeric = (v) => v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));
  const number = (v) => (numeric(v) ? Number(v) : null);
  const date = (d) => /^\d{4}-\d{2}-\d{2}$/.test(d || '') && Number.isFinite(Date.parse(d));
  const quarter = (d) => d.slice(0, 4) + ' Q' + (Math.floor((Number(d.slice(5, 7)) - 1) / 3) + 1);
  function priceWindows(prices, window) {
    if (!Number.isSafeInteger(window) || window < 1) return [];
    const sessions = prices?.sessions || {}, gaps = new Set(sessions.gaps), excluded = new Set(sessions.excluded);
    const closes = new Map(), amounts = new Map();
    for (const r of prices?.history || []) {
      if (!date(r.date) || r.date === prices.partial_session || (sessions.through && r.date > sessions.through) || excluded.has(r.date)) continue;
      const weekday = new Date(r.date).getUTCDay();
      if (weekday === 0 || weekday === 6) continue;
      const close = numeric(r.close) && Number(r.close) > 0 ? Number(r.close) : null;
      const amount=number(r.turnover);
      amounts.set(r.date, amounts.has(r.date) && amounts.get(r.date)!==amount ? null : amount);
      closes.set(r.date, closes.has(r.date) && closes.get(r.date) !== close ? null : close);
    }
    let segment = [];
    return [...closes.keys()].sort().map(day => {
      const close = closes.get(day);
      if (gaps.has(day) || close === null) segment = [];
      if (close !== null) segment.push(close);
      const row = {date:day, close, turnover:close===null?null:amounts.get(day), breakBefore:gaps.has(day), count:Math.min(segment.length,window), sma:null, price_z:null};
      if (segment.length < window) return row;
      const first = segment.length-window, anchor = segment[first];
      let difference = 0, variance = 0;
      for (let i=first; i<segment.length; i++) difference += (segment[i]-anchor)/window;
      for (let i=first; i<segment.length; i++) variance += ((segment[i]-anchor)-difference)**2/window;
      row.sma = anchor+difference;
      if (variance > 0) row.price_z = ((close-anchor)-difference)/Math.sqrt(variance);
      return row;
    });
  }
  function compact(v, precision = 2) {
    if (!numeric(v)) return '—';
    const a = Math.abs(v);
    const [scale, suffix] =
      a >= 1e12 ? [1e12, '조'] : a >= 1e8 ? [1e8, '억'] : a >= 1e4 ? [1e4, '만'] : [1, ''];
    return (v / scale).toLocaleString('ko-KR', { maximumFractionDigits: precision }) + suffix;
  }
  function el(tag, attrs, text) {
    const node = document.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, String(value));
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function empty(box, message) {
    box.replaceChildren();
    const p = document.createElement('div');
    p.className = 'empty';
    p.textContent = message;
    box.append(p);
  }
  function frame(box, label, right = false) {
    box.replaceChildren();
    const width = Math.max(260, Math.round(box.clientWidth || 600)),
      height = Math.max(190, Math.min(263, innerWidth * 0.18));
    const svg = el('svg', {
      viewBox: '0 0 ' + width + ' ' + height,
      role: 'img',
      'aria-label': label,
      tabindex: 0,
    });
    const left = 49,
      end = width - (right ? 44 : 12),
      top = 12,
      bottom = height - 28;
    svg.append(el('title', {}, label));
    box.append(svg);
    return { svg, width, height, left, end, top, bottom };
  }
  function horizontal(svg, x, x2, y) {
    svg.append(el('line', { x1: x, x2, y1: y, y2: y, class: 'gridline' }));
  }
  function label(svg, x, y, txt, anchor = 'end') {
    svg.append(el('text', { x, y, 'text-anchor': anchor }, txt));
  }
  function xLabels(f, rows, position, format) {
    const count = Math.min(rows.length, f.width < 480 ? 4 : 7);
    const seen = new Set();
    for (let i = 0; i < count; i++) {
      const idx = count <= 1 ? 0 : Math.round((i * (rows.length - 1)) / (count - 1));
      const x = position(rows[idx], idx),
        txt = format(rows[idx]);
      if (seen.has(txt)) continue;
      seen.add(txt);
      label(f.svg, x, f.bottom + 22, txt, idx === 0 ? 'start' : idx === rows.length - 1 ? 'end' : 'middle');
    }
  }
  function paths(rows, x, y, read, maxGap) {
    const runs = [];
    let last = null,
      run = [];
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i],
        v = number(read(r)),
        t = Date.parse(r.date);
      if (v === null || r.breakBefore || (last !== null && t - last > maxGap)) {
        if (run.length) runs.push(run);
        run = [];
      }
      if (v !== null) {
        run.push([x(r, i), y(v)]);
        last = t;
      } else last = null;
    }
    if (run.length) runs.push(run);
    return runs;
  }
  const curve = (p) => p.map((a, i) => (i ? 'L' : 'M') + a[0].toFixed(1) + ' ' + a[1].toFixed(1)).join(' ');
  function interact(box, f, rows, position, description, select) {
    const tooltip = document.createElement('div');
    tooltip.className = 'tooltip';
    tooltip.hidden = true;
    box.append(tooltip);
    const locator = el('line', {
      x1: 0,
      x2: 0,
      y1: f.top,
      y2: f.bottom,
      stroke: '#7b8279',
      'stroke-dasharray': '3 4',
      visibility: 'hidden',
    });
    f.svg.append(locator);
    let index = rows.length - 1;
    const show = (i) => {
      index = Math.max(0, Math.min(rows.length - 1, i));
      const row = rows[index],
        x = position(row, index);
      locator.setAttribute('x1', x);
      locator.setAttribute('x2', x);
      locator.setAttribute('visibility', 'visible');
      tooltip.textContent = description(row);
      tooltip.hidden = false;
      tooltip.style.top = '2px';
      tooltip.style.left = Math.max(0, Math.min(box.clientWidth - tooltip.offsetWidth, x + 8)) + 'px';
    };
    const hide = () => {
      tooltip.hidden = true;
      locator.setAttribute('visibility', 'hidden');
    };
    const eventIndex = (e) => {
      const rect = f.svg.getBoundingClientRect(),
        x = ((e.clientX - rect.left) / Math.max(1, rect.width)) * f.width;
      let lo = 0,
        hi = rows.length - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (position(rows[mid], mid) < x) lo = mid + 1;
        else hi = mid;
      }
      return lo > 0 && x - position(rows[lo - 1], lo - 1) < position(rows[lo], lo) - x ? lo - 1 : lo;
    };
    f.svg.addEventListener('pointermove', (e) => show(eventIndex(e)));
    f.svg.addEventListener('pointerleave', hide);
    f.svg.addEventListener('blur', hide);
    f.svg.addEventListener('focus', () => show(index));
    f.svg.addEventListener('click', (e) => {
      const i = eventIndex(e);
      show(i);
      if (select) select(rows[i]);
    });
    f.svg.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault();
        show(index + (e.key === 'ArrowLeft' ? -1 : 1));
      }
      if (e.key === 'Home' || e.key === 'End') {
        e.preventDefault();
        show(e.key === 'Home' ? 0 : rows.length - 1);
      }
      if ((e.key === 'Enter' || e.key === ' ') && select) {
        e.preventDefault();
        select(rows[index]);
      }
      if (e.key === 'Escape') hide();
    });
  }
  function series(box, rows, opts) {
    const valid = rows.filter((r) => numeric(r.value));
    if (!valid.length) return empty(box, opts.emptyMessage);
    const f = frame(box, opts.label + ' 추이. 방향키로 날짜별 값 확인.');
    const first = Date.parse(rows[0].date),
      last = Date.parse(rows.at(-1).date);
    const x = (r) =>
      first === last
        ? (f.left + f.end) / 2
        : f.left + ((Date.parse(r.date) - first) / (last - first)) * (f.end - f.left);
    const values = valid.map((r) => r.value);
    if (opts.overlay) for (const r of rows) if (numeric(r.sma)) values.push(r.sma);
    let min = Math.min(...values),
      max = Math.max(...values);
    if (opts.zero) {
      min = Math.min(min, 0);
      max = Math.max(max, 0);
    }
    const spread = max - min || Math.max(Math.abs(max) * 0.1, 1);
    if (min === max) {
      min -= spread * 0.5;
      max += spread * 0.5;
    } else {
      max += spread * 0.06;
      if (min !== 0) min -= spread * 0.06;
    }
    const y = (v) => f.bottom - ((v - min) / (max - min)) * (f.bottom - f.top);
    for (let i = 0; i <= 4; i++) {
      const value = min + ((max - min) * i) / 4;
      horizontal(f.svg, f.left, f.end, y(value));
      label(f.svg, f.left - 6, y(value) + 4, compact(value, 1));
    }
    xLabels(f, rows, x, (r) => (last - first < day * 450 ? r.date.slice(2, 7) : r.date.slice(0, 4)));
    const fillId = 'plot-fill-' + ++chartSequence;
    const defs = el('defs'),
      gradient = el('linearGradient', { id: fillId, x1: 0, x2: 0, y1: 0, y2: 1 });
    gradient.append(
      el('stop', { offset: '0%', 'stop-color': '#8d948a', 'stop-opacity': '.29' }),
      el('stop', { offset: '100%', 'stop-color': '#afb5aa', 'stop-opacity': '.035' }),
    );
    defs.append(gradient);
    f.svg.append(defs);
    for (const run of paths(rows, x, y, (r) => r.value, day * (opts.maxGapDays || (opts.price ? 15 : 145)))) {
      const path = curve(run),
        startX = run[0][0],
        endX = run.at(-1)[0];
      if (run.length > 1)
        f.svg.append(
          el('path', {
            d: path + ' L' + endX + ' ' + f.bottom + ' L' + startX + ' ' + f.bottom + ' Z',
            fill: 'url(#' + fillId + ')',
          }),
        );
      f.svg.append(
        el('path', {
          d: path,
          fill: 'none',
          stroke: '#232922',
          'stroke-width': 2.2,
          'stroke-linejoin': 'round',
          'stroke-linecap': 'round',
        }),
      );
    }
    if (opts.overlay) {
      for (const run of paths(rows,x,y,r=>r.sma,day*15))
        f.svg.append(el('path',{d:curve(run),fill:'none',stroke:'#996027','stroke-width':2,'stroke-dasharray':'6 3'}));
    }
    const closes = new Map(opts.quarterPrices.map((q) => [q.price_date, q]));
    for (const r of rows) {
      const fiscal = closes.get(r.date);
      if (!numeric(r.value) || opts.markers === false || (opts.price && !fiscal)) continue;
      const dot = el('circle', {
        cx: x(r),
        cy: y(opts.price ? fiscal.quarter_close : r.value),
        r: rows.length < 15 ? 3.5 : 2.6,
        class: 'marker',
      });
      dot.append(
        el(
          'title',
          {},
          opts.price
            ? fiscal.date + ' 분기 · ' + r.date + ' 종가 ' + opts.format(fiscal.quarter_close, r)
            : r.date + ' · ' + opts.format(r.value, r),
        ),
      );
      f.svg.append(dot);
    }
    interact(
      box,
      f,
      rows,
      x,
      (r) =>
        r.date +
        '\n' +
        opts.label +
        '  ' +
        opts.format(r.value, r) + (opts.overlay && numeric(r.sma) ? '\n'+opts.overlay+'  '+opts.format(r.sma,r) : '') +
        (opts.price && closes.has(r.date) ? '\n회계분기 말 ' + closes.get(r.date).date : ''),
    );
  }
  function coverageText(row) {
    if (row.confirmed) return '공시 확인 완료';
    if (row.covered) return '분기 자료 수집 · 정정 검토 중';
    return row.trades.length ? '일부 공시 확인' : '수집 범위 미확인';
  }
  function insider(box, rows, select) {
    const valuations = rows.flatMap((r) => r.valuations);
    if (
      !rows.some((r) => r.confirmed || r.trades.length) &&
      !valuations.some((v) => numeric(v.per) || numeric(v.psr))
    )
      return empty(box, '거래 공시의 수집 범위와 PER·PSR 값을 확인할 수 없습니다.');
    const f = frame(
      box,
      '최근 5년 분기별 매수·매도 금액(왼쪽 USD)과 PER·PSR(오른쪽 배). 분기를 선택하면 거래를 확인합니다.',
      true,
    );
    const step = (f.end - f.left) / rows.length,
      x = (r, i) => f.left + step * (i + 0.5);
    const amounts = rows.flatMap((r) => [r.buy, r.sell]).filter(numeric),
      abs = Math.max(0, ...amounts) || 1;
    const ratios = valuations.flatMap((r) => [r.per, r.psr]).filter(numeric),
      max = Math.max(0, ...ratios) || 1;
    const positions = new Map(rows.map((r, i) => [r.key, { r, i }]));
    function valuationX(v) {
      const { r, i } = positions.get(quarter(v.date));
      const fraction =
        (Date.parse(v.date) - Date.parse(r.from) + day / 2) /
        (Date.parse(r.through) - Date.parse(r.from) + day);
      return f.left + step * (i + fraction);
    }
    const center = (f.top + f.bottom) / 2,
      yA = (v) => center - (v / abs) * (center - f.top) * 0.92,
      yR = (v) => f.bottom - (v / max) * (f.bottom - f.top) * 0.96;
    const defs = el('defs'),
      pattern = el('pattern', {
        id: 'unobserved-quarter',
        width: 6,
        height: 6,
        patternUnits: 'userSpaceOnUse',
      });
    pattern.append(
      el('path', { d: 'M-1 1 1 -1 M0 6 6 0 M5 7 7 5', fill: 'none', stroke: '#dfe3dc', 'stroke-width': 1 }),
    );
    defs.append(pattern);
    f.svg.append(defs);
    for (const [i, row] of rows.entries())
      if (!row.covered)
        f.svg.append(
          el('rect', {
            x: x(row, i) - step / 2,
            y: f.top,
            width: step,
            height: f.bottom - f.top,
            fill: 'url(#unobserved-quarter)',
            'aria-label': row.key + ' ' + coverageText(row),
          }),
        );
    for (let i = 0; i <= 4; i++) {
      const v = abs * (1 - i / 2);
      horizontal(f.svg, f.left, f.end, yA(v));
      if (amounts.some((v) => v > 0)) label(f.svg, f.left - 5, yA(v) + 4, compact(v, 1));
    }
    if (ratios.length)
      for (let i = 0; i <= 2; i++) {
        const m = (max * i) / 2;
        label(f.svg, f.end + 5, yR(m) + 4, compact(m, 1) + '×', 'start');
      }
    f.svg.append(
      el('line', { x1: f.left, x2: f.end, y1: center, y2: center, stroke: '#90978d', 'stroke-width': 1 }),
    );
    for (const [i, r] of rows.entries())
      for (const [value, color] of [
        [r.buy, '#245ba8'],
        [-r.sell, '#b13c38'],
      ]) {
        if (!numeric(value) || value === 0) continue;
        const yy = yA(value);
        const height = Math.max(1, Math.abs(yy - center));
        f.svg.append(
          el('rect', {
            x: x(r, i) - step * 0.25,
            y: value > 0 ? center - height : center,
            width: step * 0.5,
            height,
            fill: color,
            'aria-label':
              r.key + (value > 0 ? ' 매수 ' : ' 매도 ') + Math.abs(value).toLocaleString('ko-KR') + ' USD',
          }),
        );
      }
    for (const [key, stroke, dash] of [
      ['per', '#252b24', ''],
      ['psr', '#777f75', '5 3'],
    ]) {
      for (const run of paths(valuations, valuationX, yR, (r) => r[key], day * 145)) {
        f.svg.append(
          el('path', { d: curve(run), fill: 'none', stroke, 'stroke-width': 1.9, 'stroke-dasharray': dash }),
        );
        for (const [cx, cy] of run)
          f.svg.append(el('circle', { cx, cy, r: 2, fill: 'white', stroke, 'stroke-width': 1.2 }));
      }
    }
    xLabels(f, rows, x, (r) => r.date.slice(0, 4));
    const tradeAmount = (row, code) => {
      const trades = row.trades.filter((t) => t.code === code);
      const recorded = trades.filter((t) => numeric(t.amount));
      if (!recorded.length)
        return trades.length
          ? '금액 미확인'
          : row.confirmed
            ? '0 USD'
            : row.covered
              ? '정정 검토 중'
              : '미확인';
      const total = code === 'P' ? row.buy : row.sell;
      return compact(total) + ' USD' + (recorded.length < trades.length ? ' (공개분)' : '');
    };
    interact(
      box,
      f,
      rows,
      x,
      (r) =>
        r.key +
        ' · ' +
        coverageText(r) +
        '\n매수 ' +
        tradeAmount(r, 'P') +
        ' · 매도 ' +
        tradeAmount(r, 'S') +
        r.valuations
          .map((v) => '\n' + v.date + ' · PER ' + compact(v.per) + ' · PSR ' + compact(v.psr))
          .join(''),
      select,
    );
  }
  return { compact, numeric, date, quarter, series, insider, coverageText, empty, priceWindows };
})();
