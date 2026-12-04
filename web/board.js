'use strict';
/* Helpers shared by the 수급체크 and 내부자 pages. Every API string goes through textContent. */
const $ = (selector, root = document) => root.querySelector(selector);

function h(tag, props, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value == null || value === false) continue;
    if (key === 'class') element.className = value;
    else if (key.startsWith('on')) element.addEventListener(key.slice(2), value);
    else element.setAttribute(key, value === true ? '' : value);
  }
  element.append(...children.flat(2).filter((child) => child != null && child !== false));
  return element;
}

function money(value, signed = false) {
  if (value == null || Number.isNaN(value)) return '—';
  const abs = Math.abs(value);
  const sign = value < 0 ? '-' : signed && value > 0 ? '+' : '';
  const units = [[1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'K']];
  for (const [size, unit] of units) {
    // 99.96% of a unit already rounds to the next one at three significant digits, so promote it.
    if (abs >= size * 0.9995) {
      const scaled = abs / size;
      return sign + '$' + (scaled >= 999.5 ? Math.round(scaled).toLocaleString('en-US') : scaled.toPrecision(3)) + unit;
    }
  }
  return sign + '$' + Math.round(abs).toLocaleString('en-US');
}

function percent(value, signed = false) {
  if (value == null || Number.isNaN(value)) return '—';
  const abs = Math.abs(value);
  const digits = abs >= 100 ? 0 : abs >= 10 ? 1 : abs >= 1 ? 2 : abs >= 0.1 ? 3 : 4;
  const text = abs >= 1000 ? Math.round(abs).toLocaleString('en-US') : abs.toFixed(digits);
  return (value < 0 ? '-' : signed && value > 0 ? '+' : '') + text + '%';
}

function points(value) {
  return value == null ? '—' : (value > 0 ? '+' : '') + value.toFixed(2) + '%p';
}

const tone = (value) => (value > 0 ? 'pos' : value < 0 ? 'neg' : '');

async function getJSON(url, options) {
  const response = await fetch(url, options);
  let data = null;
  try {
    data = await response.json();
  } catch {
    /* A failed request without a JSON body still gets the generic message below. */
  }
  if (!response.ok) throw new Error((data && data.detail) || '요청에 실패했습니다.');
  return data;
}

/** Connected radio segments. Returns the element and a setter that does not fire the change callback. */
function segmented(label, options, value, onChange, extra = '') {
  const group = h('div', { class: 'seg ' + extra, role: 'radiogroup', 'aria-label': label });
  const buttons = new Map();
  const select = (key) => {
    for (const [name, button] of buttons) {
      button.setAttribute('aria-checked', String(name === key));
      button.tabIndex = name === key ? 0 : -1;
    }
  };
  options.forEach(([key, text]) => {
    const button = h('button', { type: 'button', role: 'radio', 'data-key': key, onclick: () => { select(key); onChange(key); } }, text);
    buttons.set(key, button);
    group.append(button);
  });
  group.addEventListener('keydown', (event) => {
    const keys = [...buttons.keys()];
    const at = keys.findIndex((key) => buttons.get(key).getAttribute('aria-checked') === 'true');
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const next = keys[(at + step + keys.length) % keys.length];
    select(next);
    buttons.get(next).focus();
    onChange(next);
  });
  select(value);
  return { element: group, set: select };
}

function stockLink(ticker, name) {
  return h('a', { href: '/?ticker=' + encodeURIComponent(ticker), title: ticker + ' 종목 페이지로 이동' }, h('b', null, ticker), name ? h('span', null, name) : null);
}

function meter(value, max, extra = '') {
  const width = max > 0 && value > 0 ? Math.max(2, Math.min(100, (100 * value) / max)) : 0;
  return h('span', { class: 'meter ' + extra, 'aria-hidden': 'true' }, h('i', { style: '--w:' + width.toFixed(1) + '%' }));
}

function cell(content, cls = '') {
  const td = h('td', { class: cls });
  if (content instanceof Node) td.append(content);
  else td.textContent = content == null ? '' : String(content);
  return td;
}

function header(labels) {
  const row = h('tr');
  for (const item of labels) {
    const [text, cls] = Array.isArray(item) ? item : [item, ''];
    row.append(h('th', { class: cls, scope: 'col' }, text));
  }
  return h('thead', null, row);
}

/* A detail row spans the whole table; pin its content to the width the reader can actually see. */
function fitDetail(host) {
  const wrap = host.closest('.table-wrap');
  if (wrap) host.style.setProperty('--fit', wrap.clientWidth + 'px');
}
window.addEventListener('resize', () => document.querySelectorAll('.detail-row .detail').forEach(fitDetail));

/* Give the sticky header a surface once the page has scrolled. */
(function watchScroll() {
  const bar = document.querySelector('.site-header');
  if (!bar) return;
  const update = () => bar.classList.toggle('scrolled', window.scrollY > 4);
  window.addEventListener('scroll', update, { passive: true });
  update();
})();
