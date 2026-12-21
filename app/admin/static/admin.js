const TOKEN_STORAGE_KEY = 'cpn_admin_token';

const state = {
  authHeader: null,
  authMode: null,
  activeTab: 'overview',
  chartDays: 30,
  outageDays: '30',
  outageKind: 'districts',
  outageStats: null,
  streetRequestId: 0,
  usersOffset: 0,
  usersLimit: 40,
  logsTimer: null,
  overview: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function esc(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function fmtNum(n) {
  if (n === null || n === undefined) return '—';
  return Number(n).toLocaleString('ru-RU');
}

function fmtDateTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString('ru-RU', {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function fmtLogTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString('ru-RU', {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

function showToast(text) {
  const el = $('#toast');
  el.textContent = text;
  el.hidden = false;
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => { el.hidden = true; }, 3200);
}

function initTheme() {
  const tg = window.Telegram?.WebApp;
  const saved = localStorage.getItem('cpn_admin_theme');
  const dark = saved ? saved === 'dark' : (tg?.colorScheme === 'dark' || window.matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  if (tg) {
    tg.ready();
    tg.expand();
  }
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.authHeader) headers.Authorization = state.authHeader;
  if (options.body && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
  const res = await fetch(path, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

function getTmaInitData() {
  const tgData = window.Telegram?.WebApp?.initData;
  if (tgData) return tgData;
  const hashData = new URLSearchParams(location.hash.slice(1)).get('tgWebAppData');
  if (hashData) return hashData;
  try {
    return sessionStorage.getItem('cpn_tma_init_data') || '';
  } catch {
    return '';
  }
}

async function tryAuthenticate() {
  const initData = getTmaInitData();
  if (initData) {
    state.authHeader = `tma ${initData}`;
    try {
      const me = await api('/admin/api/me');
      onAuthenticated(me);
      return;
    } catch (err) {
      if (err.status === 403) {
        showAuthScreen('Доступ запрещён: ваш Telegram ID не входит в ADMIN_IDS.');
        return;
      }
      state.authHeader = null;
    }
  }

  const savedToken = localStorage.getItem(TOKEN_STORAGE_KEY);
  if (savedToken) {
    state.authHeader = `Bearer ${savedToken}`;
    try {
      const me = await api('/admin/api/me');
      onAuthenticated(me);
      return;
    } catch {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
      state.authHeader = null;
    }
  }

  showAuthScreen();
}

function showAuthScreen(errorMsg = '') {
  $('#app').hidden = true;
  $('#auth-screen').hidden = false;
  const errEl = $('#auth-error');
  if (errorMsg) {
    errEl.textContent = errorMsg;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
}

function onAuthenticated(me) {
  state.authMode = me.authMode;
  $('#auth-screen').hidden = true;
  $('#app').hidden = false;
  $('#logout-btn').hidden = me.authMode !== 'token';
  const backLink = $('#back-miniapp-btn');
  const miniappUrl = (me.miniappPath || '/miniapp/') + location.hash;
  if (backLink) {
    backLink.hidden = false;
    backLink.href = miniappUrl;
  }
  const tg = window.Telegram?.WebApp;
  if (me.authMode === 'tma' && tg?.isVersionAtLeast?.('6.1')) {
    tg.BackButton.onClick(() => location.assign(miniappUrl));
    tg.BackButton.show();
  }
  const modeLabel = me.authMode === 'tma' ? 'Telegram Mini App' : 'Браузер (токен)';
  $('#identity-line').textContent = `${me.displayName} · ${modeLabel}`;
  loadActiveTab(true);
}

function deltaBadge(val, label) {
  if (val === null || val === undefined) return '';
  const sign = val > 0 ? '+' : '';
  const cls = val > 0 ? 'pos' : val < 0 ? 'neg' : 'neu';
  return `<span class="delta ${cls}">${sign}${fmtNum(val)} ${label}</span>`;
}

function fmtHours(hours) {
  if (!hours) return '0 ч';
  return `${Number(hours).toLocaleString('ru-RU', { maximumFractionDigits: 1 })} ч`;
}

function renderOutageStats() {
  const data = state.outageStats;
  const listEl = $('#top-outage-places-list');
  const pillEl = $('#outage-stats-pill');
  if (!data || !listEl) return;
  pillEl.textContent = `Участков: ${fmtNum(data.totalSegments)} · дней: ${fmtNum(data.totalOutageDays)}`;
  const items = data[state.outageKind] || [];
  if (!items.length) {
    listEl.innerHTML = '<p class="muted">За выбранный период данных по этой категории пока нет.</p>';
    return;
  }
  const maxOutages = items[0].outages || 1;
  listEl.innerHTML = items.map((item, i) => {
    const sub = item.subtitle ? ` <span class="muted">· ${esc(item.subtitle)}</span>` : '';
    const fullNote = state.outageKind === 'districts' && item.fullOutages
      ? ` · весь: ${fmtNum(item.fullOutages)}`
      : '';
    return `
      <div class="bar-row">
        <div class="bar-top">
          <span class="bar-name">${i + 1}. ${esc(item.name)}${sub}</span>
          <span class="bar-val"><strong>${fmtNum(item.outages)} откл.</strong> · ${fmtHours(item.totalHours)}${fullNote}</span>
        </div>
        <div class="bar-track"><div class="bar-fill" style="width:${Math.max(4, (item.outages / maxOutages) * 100)}%"></div></div>
      </div>
    `;
  }).join('');
}

async function loadOutageStats() {
  const data = await api(`/admin/api/outage-stats?days=${encodeURIComponent(state.outageDays)}`);
  state.outageStats = data;
  renderOutageStats();
}

function renderUnmatchedSegments(data) {
  const pillEl = $('#unmatched-segments-pill');
  const listEl = $('#unmatched-segments-list');
  if (!pillEl || !listEl) return;
  pillEl.textContent = `Найдено: ${fmtNum(data.unmatchedCount)} из ${fmtNum(data.scanned)}`;
  const items = data.items || [];
  if (!items.length) {
    listEl.innerHTML = '<p class="muted">Все недавние активные участки успешно распознаны по справочнику.</p>';
    return;
  }
  listEl.innerHTML = items.map((seg) => {
    const timeRange = seg.endsAt
      ? `${seg.startsAt}–${seg.endsAt}`
      : `${seg.startsAt || ''} (${seg.durationText || 'без конца'})`;
    const fallbackParts = [];
    if (seg.locality) fallbackParts.push(`locality: ${seg.locality}`);
    if (seg.landmarks?.length) fallbackParts.push(`landmarks: ${seg.landmarks.join(', ')}`);
    const meta = fallbackParts.length ? `<div class="muted">${esc(fallbackParts.join(' · '))}</div>` : '';
    return `
      <div class="check-item">
        <div class="check-top">
          <strong>${esc(seg.eventDate || '—')} · ${esc(timeRange)}</strong>
          ${seg.id ? `<span class="pill">#${fmtNum(seg.id)}</span>` : ''}
        </div>
        <div>${esc(seg.rawZone)}</div>
        ${meta}
      </div>
    `;
  }).join('');
}

async function loadUnmatchedSegments() {
  const data = await api('/admin/api/unmatched-segments?limit=20');
  renderUnmatchedSegments(data);
}

const mentionPlurals = new Intl.PluralRules('ru');
const mentionForms = { one: 'упоминание', few: 'упоминания', many: 'упоминаний' };

function unmatchedStreetRow(item) {
  const row = $('#unmatched-street-template').content.firstElementChild.cloneNode(true);
  row.querySelector('.street-name').textContent = item.name;
  row.querySelector('.street-district').textContent = item.district;
  row.querySelector('.street-reason').textContent = item.reason;
  if (item.suggestion) {
    row.querySelector('.street-suggestion').textContent = `Вариант на карте — ${item.suggestion}`;
  }
  const mentions = mentionForms[mentionPlurals.select(item.count)];
  row.querySelector('.street-count').textContent = `${fmtNum(item.count)} ${mentions}`;
  const source = row.querySelector('a');
  const date = item.lastDate.split('-').reverse().join('.');
  source.textContent = `Отключение ${date}`;
  if (/^https?:\/\//i.test(item.sourceUrl)) {
    source.href = item.sourceUrl;
    source.setAttribute('aria-label', `Открыть объявление об отключении ${date} — ${item.name}`);
  } else {
    source.replaceWith(source.textContent);
  }
  return row;
}

async function loadUnmatchedStreets() {
  const requestId = ++state.streetRequestId;
  const pill = $('#unmatched-streets-pill');
  const list = $('#unmatched-streets-list');
  const status = $('#unmatched-streets-status');
  const retry = $('#unmatched-streets-retry');
  const pager = $('#unmatched-streets-pager');
  status.textContent = 'Загружаем улицы…';
  retry.hidden = true;
  try {
    const { items } = await api('/admin/api/unmatched-streets?days=90');
    if (requestId !== state.streetRequestId) return;
    const limit = 5;
    const prev = $('#unmatched-streets-prev');
    const next = $('#unmatched-streets-next');
    function showPage(offset) {
      const end = Math.min(offset + limit, items.length);
      list.replaceChildren(...items.slice(offset, end).map(unmatchedStreetRow));
      if (items.length <= limit) return;
      prev.disabled = offset === 0;
      next.disabled = end === items.length;
      $('#unmatched-streets-range').textContent = `${offset + 1}–${end} из ${fmtNum(items.length)}`;
      prev.onclick = () => showPage(offset - limit);
      next.onclick = () => showPage(end);
    }
    showPage(0);
    pill.hidden = false;
    pill.textContent = `Всего ${fmtNum(items.length)}`;
    pager.hidden = items.length <= limit;
    status.textContent = items.length ? '' : 'Нераспознанных улиц за этот период нет.';
  } catch {
    if (requestId !== state.streetRequestId) return;
    list.replaceChildren();
    pill.hidden = true;
    pager.hidden = true;
    status.textContent = 'Не удалось загрузить список улиц.';
    retry.hidden = false;
  }
}

async function copyOutageStatsForChannel() {
  const data = state.outageStats;
  if (!data) return;
  const items = (data[state.outageKind] || []).slice(0, 10);
  if (!items.length) {
    showToast('Нет данных для копирования');
    return;
  }
  const periodLabel = state.outageDays === 'all' ? 'за всё время' : `за ${state.outageDays} дней`;
  const kindLabel = state.outageKind === 'districts'
    ? 'Районы'
    : state.outageKind === 'settlements'
      ? 'Населённые пункты'
      : 'Улицы Грозного';
  const lines = [
    `⚡ Самые частые плановые отключения ${periodLabel} (${kindLabel}):`,
    '',
    ...items.map((item, i) => `${i + 1}. ${item.name} — ${item.outages} откл. (~${fmtHours(item.totalHours)})`),
  ];
  try {
    await navigator.clipboard.writeText(lines.join('\n'));
    showToast('Сводка скопирована для канала');
  } catch {
    showToast('Не удалось скопировать в буфер обмена');
  }
}

async function loadOverview(refresh = false) {
  const data = await api(`/admin/api/overview${refresh ? '?refresh=1' : ''}`);
  state.overview = data;
  loadOutageStats().catch(() => {});
  loadUnmatchedSegments().catch(() => {});
  loadUnmatchedStreets();

  const dot = $('#source-dot');
  dot.className = 'brand-dot ' + (data.source?.status === 'success' ? 'ok' : data.source ? 'err' : '');

  const ch = data.channel;
  let channelValue = '—';
  let channelMeta = 'Укажите CHANNEL_ID в .env';
  if (ch.configured) {
    if (ch.subscribers !== null) {
      channelValue = fmtNum(ch.subscribers);
      const titlePart = ch.title ? `${esc(ch.title)} · ` : '';
      const deltas = [deltaBadge(ch.delta24h, '24ч'), deltaBadge(ch.delta7d, '7д')].filter(Boolean).join(' ');
      channelMeta = `${titlePart}${deltas || 'Снимки копятся каждый час'}`;
    } else {
      channelValue = 'Ошибка';
      channelMeta = esc(ch.error || 'Бот должен быть админом канала');
    }
  }

  const bot = data.bot;
  const subs = data.subscriptions;
  const notif = data.notifications;

  $('#start-source-rows').innerHTML = bot.byStartSource.map(row => `
    <tr>
      <td>${esc(row.source || 'без источника')}</td>
      <td>${fmtNum(row.total)}</td>
      <td>${fmtNum(row.active)}</td>
      <td>${fmtNum(row.activeWithZones)}</td>
    </tr>
  `).join('') || '<tr><td colspan="4" class="muted">Пока нет пользователей</td></tr>';

  $('#kpi-grid').innerHTML = `
    <div class="kpi-card">
      <div class="kpi-label">Подписчики канала</div>
      <div class="kpi-value">${channelValue}</div>
      <div class="kpi-meta">${channelMeta}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Пользователи бота</div>
      <div class="kpi-value">${fmtNum(bot.totalUsers)} ${deltaBadge(bot.newLast7d, '7д')}</div>
      <div class="kpi-meta">Активных: <b>${fmtNum(bot.activeUsers)}</b> · Неактивных: ${fmtNum(bot.inactiveUsers)} · За 24ч: +${fmtNum(bot.newLast24h)}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">С подпиской на районы</div>
      <div class="kpi-value">${fmtNum(bot.subscribedUsers)}</div>
      <div class="kpi-meta">Всего подписок: <b>${fmtNum(subs.totalSubscriptions)}</b> · В среднем ${subs.avgPerSubscribedUser} зоны/чел.</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">В нескольких районах (2+)</div>
      <div class="kpi-value">${fmtNum(subs.multiZoneUsers)} <span class="delta neu">${subs.multiZoneSharePct}%</span></div>
      <div class="kpi-meta">Доля среди подписчиков · Без подписок: ${fmtNum(bot.withoutSubscriptions)}</div>
    </div>
  `;

  $('#unique-zones-pill').textContent = `Уникальных зон: ${fmtNum(subs.uniqueZones)}`;
  $('#multi-zone-pill').textContent = `2+ зон: ${fmtNum(subs.multiZoneUsers)} (${subs.multiZoneSharePct}%)`;

  // Топ зон
  const topEl = $('#top-zones-list');
  if (!subs.topZones.length) {
    topEl.innerHTML = '<p class="muted">Подписок на районы и зоны пока нет.</p>';
  } else {
    const maxCount = subs.topZones[0].subscribers || 1;
    topEl.innerHTML = subs.topZones.map((z, i) => `
      <div class="bar-row">
        <div class="bar-top">
          <span class="bar-name">${i + 1}. ${esc(z.name)}</span>
          <span class="bar-val"><strong>${fmtNum(z.subscribers)}</strong> · ${z.sharePct}%</span>
        </div>
        <div class="bar-track"><div class="bar-fill" style="width:${Math.max(3, (z.subscribers / maxCount) * 100)}%"></div></div>
      </div>
    `).join('');
  }

  // Подписки по категориям
  const kindsEl = $('#subscription-kinds-list');
  if (kindsEl) {
    const kinds = subs.byKind || [];
    const maxKind = Math.max(1, ...kinds.map((k) => k.count));
    kindsEl.innerHTML = kinds.map((k) => `
      <div class="bar-row">
        <div class="bar-top">
          <span class="bar-name">${esc(k.label)}</span>
          <span class="bar-val"><strong>${fmtNum(k.count)}</strong> · ${k.sharePct}% (${fmtNum(k.users)} чел.)</span>
        </div>
        <div class="bar-track"><div class="bar-fill" style="width:${k.count ? Math.max(3, (k.count / maxKind) * 100) : 0}%"></div></div>
      </div>
    `).join('');
  }

  // Распределение
  const distEl = $('#distribution-list');
  const maxDist = Math.max(1, ...subs.distribution.map((d) => d.count));
  const totalU = Math.max(1, bot.totalUsers);
  distEl.innerHTML = subs.distribution.map((d) => {
    const pct = Math.round((d.count / totalU) * 1000) / 10;
    return `
      <div class="bar-row">
        <div class="bar-top">
          <span class="bar-name">${esc(d.label)}</span>
          <span class="bar-val"><strong>${fmtNum(d.count)}</strong> · ${pct}%</span>
        </div>
        <div class="bar-track"><div class="bar-fill" style="width:${d.count ? Math.max(3, (d.count / maxDist) * 100) : 0}%"></div></div>
      </div>
    `;
  }).join('');

  // Частые пары
  const pairsEl = $('#pairs-list');
  if (!subs.popularPairs.length) {
    pairsEl.innerHTML = '<p class="muted">Пока недостаточно пользователей с 2+ подписками.</p>';
  } else {
    pairsEl.innerHTML = subs.popularPairs.map((p) => `
      <div class="pair-item">
        <span>${esc(p.zones[0])} <b>+</b> ${esc(p.zones[1])}</span>
        <span class="pill">${fmtNum(p.users)} чел.</span>
      </div>
    `).join('');
  }

  // Уведомления
  const types = notif.byType || {};
  $('#notifications-summary').innerHTML = `
    <div class="mini-stat"><div class="lbl">Всего уведомлений</div><div class="num">${fmtNum(notif.total)}</div></div>
    <div class="mini-stat"><div class="lbl">За 24 часа</div><div class="num">${fmtNum(notif.last24h)}</div></div>
    <div class="mini-stat"><div class="lbl">За 7 дней</div><div class="num">${fmtNum(notif.last7d)}</div></div>
    <div class="mini-stat"><div class="lbl">Отключений в БД</div><div class="num">${fmtNum(notif.outagesTotal)}</div></div>
    <div class="mini-stat"><div class="lbl">Активных участков</div><div class="num">${fmtNum(notif.activeSegments)}</div></div>
    <div class="mini-stat"><div class="lbl">Сохранённых адресов</div><div class="num">${fmtNum(bot.totalAddresses)}</div></div>
    <div class="mini-stat"><div class="lbl">Первичные / Обновления</div><div class="num">${fmtNum(types.initial || 0)} / ${fmtNum(types.update || 0)}</div></div>
    <div class="mini-stat"><div class="lbl">Напоминания / Бэкфилл</div><div class="num">${fmtNum(types.reminder || 0)} / ${fmtNum(types.backfill || 0)}</div></div>
  `;

  // Источник
  const srcEl = $('#source-summary');
  if (!data.source) {
    srcEl.innerHTML = '<p class="muted">Проверок источника ещё не было.</p>';
  } else {
    const ok = data.source.status === 'success';
    srcEl.innerHTML = `
      <span class="status-badge ${ok ? 'ok' : 'err'}">${ok ? '● Данные актуальны' : '● Ошибка источника'}</span>
      <div>Последняя проверка: <b>${fmtDateTime(data.source.checkedAt)}</b></div>
      <div>Последний успех: <b>${fmtDateTime(data.source.lastSuccessAt)}</b></div>
      <div>Ошибок подряд: <b>${data.source.consecutiveErrors}</b></div>
      ${data.source.errorMessage ? `<div class="error-text">${esc(data.source.errorMessage)}</div>` : ''}
    `;
  }

  $('#broadcast-audience').textContent = `Активных получателей: ${fmtNum(bot.activeUsers)}`;
}

function renderLineChart(container, points, valueKey, { bar = false } = {}) {
  const valid = points.filter((p) => p[valueKey] !== null && p[valueKey] !== undefined);
  if (!valid.length) {
    container.innerHTML = '<div class="chart-empty">Нет данных за выбранный период. Снимки записываются каждый час (или нажмите «Снять снимок метрик» в Обзоре).</div>';
    return;
  }

  const w = 520;
  const h = 190;
  const padL = 40;
  const padR = 12;
  const padT = 14;
  const padB = 26;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  const vals = valid.map((p) => Number(p[valueKey]));
  const maxVal = Math.max(1, ...vals);
  const minVal = bar ? 0 : Math.min(...vals);
  const span = Math.max(1, maxVal - minVal);

  const xAt = (i) => padL + (points.length <= 1 ? plotW / 2 : (i / (points.length - 1)) * plotW);
  const yAt = (v) => padT + plotH - ((v - minVal) / span) * plotH;

  let shapes = '';
  if (bar) {
    const bw = Math.max(3, (plotW / Math.max(1, points.length)) * 0.68);
    shapes = points.map((p, i) => {
      const v = p[valueKey] ?? 0;
      const bh = (v / maxVal) * plotH;
      const x = xAt(i) - bw / 2;
      const y = padT + plotH - bh;
      return `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1, bh).toFixed(1)}" rx="2" fill="var(--accent)"><title>${p.date}: ${v}</title></rect>`;
    }).join('');
  } else {
    const coords = points
      .map((p, i) => (p[valueKey] !== null && p[valueKey] !== undefined ? [xAt(i), yAt(p[valueKey]), p] : null))
      .filter(Boolean);
    const poly = coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
    const area = `${coords[0][0].toFixed(1)},${(padT + plotH).toFixed(1)} ${poly} ${coords[coords.length - 1][0].toFixed(1)},${(padT + plotH).toFixed(1)}`;
    const dots = coords.map(([x, y, p]) => `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3" fill="var(--accent)"><title>${p.date}: ${p[valueKey]}</title></circle>`).join('');
    shapes = `
      <polygon points="${area}" fill="var(--accent-soft)" />
      <polyline points="${poly}" fill="none" stroke="var(--accent)" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" />
      ${dots}
    `;
  }

  const firstDate = points[0]?.date.slice(5) || '';
  const midDate = points[Math.floor(points.length / 2)]?.date.slice(5) || '';
  const lastDate = points[points.length - 1]?.date.slice(5) || '';

  container.innerHTML = `
    <svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
      <line x1="${padL}" y1="${padT}" x2="${w - padR}" y2="${padT}" stroke="var(--line)" stroke-dasharray="3 3" />
      <line x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}" stroke="var(--line)" />
      <text x="${padL - 6}" y="${padT + 4}" text-anchor="end" font-size="10.5" fill="var(--muted)">${fmtNum(maxVal)}</text>
      <text x="${padL - 6}" y="${padT + plotH + 3}" text-anchor="end" font-size="10.5" fill="var(--muted)">${fmtNum(minVal)}</text>
      ${shapes}
      <text x="${padL}" y="${h - 6}" font-size="10.5" fill="var(--muted)">${firstDate}</text>
      <text x="${padL + plotW / 2}" y="${h - 6}" text-anchor="middle" font-size="10.5" fill="var(--muted)">${midDate}</text>
      <text x="${w - padR}" y="${h - 6}" text-anchor="end" font-size="10.5" fill="var(--muted)">${lastDate}</text>
    </svg>
  `;
}

async function loadCharts() {
  const data = await api(`/admin/api/timeseries?days=${state.chartDays}`);
  const pts = data.points || [];
  const last = pts[pts.length - 1];
  const newSum = pts.reduce((a, p) => a + (p.newUsers || 0), 0);
  const notifSum = pts.reduce((a, p) => a + (p.notifications || 0), 0);
  const lastChan = [...pts].reverse().find((p) => p.channelSubscribers !== null && p.channelSubscribers !== undefined);

  $('#chart-bot-latest').textContent = last ? `Сейчас: ${fmtNum(last.totalUsers)}` : '—';
  $('#chart-bot-new-sum').textContent = `Всего: +${fmtNum(newSum)}`;
  $('#chart-channel-latest').textContent = lastChan ? `Последний: ${fmtNum(lastChan.channelSubscribers)}` : 'Нет снимков';
  $('#chart-notif-sum').textContent = `Всего: ${fmtNum(notifSum)}`;

  renderLineChart($('#chart-bot-total'), pts, 'totalUsers');
  renderLineChart($('#chart-bot-new'), pts, 'newUsers', { bar: true });
  renderLineChart($('#chart-channel'), pts, 'channelSubscribers');
  renderLineChart($('#chart-notif'), pts, 'notifications', { bar: true });
}

async function loadUsers() {
  const q = encodeURIComponent($('#users-search').value.trim());
  const filter = encodeURIComponent($('#users-filter').value);
  const data = await api(`/admin/api/users?q=${q}&filter=${filter}&limit=${state.usersLimit}&offset=${state.usersOffset}`);
  $('#users-count').textContent = `Найдено: ${fmtNum(data.total)}`;

  const list = $('#users-list');
  if (!data.items.length) {
    list.innerHTML = '<div class="card muted">Пользователи по фильтру не найдены.</div>';
  } else {
    list.innerHTML = data.items.map((u) => `
      <div class="user-row">
        <div class="user-top">
          <div>
            <span class="user-name">${esc(u.firstName || 'Без имени')}</span>
            ${u.username ? `<span class="muted">@${esc(u.username)}</span>` : ''}
            <span class="muted">· ID ${u.telegramId}</span>
            ${!u.isActive ? '<span class="tag inactive">Неактивен</span>' : ''}
          </div>
          <div class="user-meta">
            Регистрация: ${fmtDateTime(u.createdAt)} · Уведомлений: <b>${fmtNum(u.notificationsCount)}</b>
          </div>
        </div>
        <div class="tags">
          ${u.zones.length
            ? u.zones.map((z) => `<span class="tag">${esc(z)}</span>`).join('')
            : '<span class="muted">Нет подписок на зоны</span>'}
        </div>
      </div>
    `).join('');
  }

  const pager = $('#users-pager');
  const hasPrev = state.usersOffset > 0;
  const hasNext = state.usersOffset + state.usersLimit < data.total;
  pager.innerHTML = `
    <button class="btn btn-sm" id="users-prev" ${hasPrev ? '' : 'disabled'}>← Назад</button>
    <span class="muted" style="align-self:center">${state.usersOffset + 1}–${Math.min(data.total, state.usersOffset + data.items.length)} из ${data.total}</span>
    <button class="btn btn-sm" id="users-next" ${hasNext ? '' : 'disabled'}>Далее →</button>
  `;
  $('#users-prev')?.addEventListener('click', () => { state.usersOffset = Math.max(0, state.usersOffset - state.usersLimit); loadUsers(); });
  $('#users-next')?.addEventListener('click', () => { state.usersOffset += state.usersLimit; loadUsers(); });
}

async function loadLogs() {
  const level = encodeURIComponent($('#logs-level').value);
  const category = encodeURIComponent($('#logs-category').value);
  const q = encodeURIComponent($('#logs-search').value.trim());
  const data = await api(`/admin/api/logs?level=${level}&category=${category}&q=${q}&limit=120`);
  const el = $('#logs-list');
  if (!data.items.length) {
    el.innerHTML = '<div class="card muted">Логов по текущему фильтру пока нет.</div>';
    return;
  }
  el.innerHTML = data.items.map((item) => `
    <div class="log-row ${esc(item.level)}">
      <div class="log-head">
        <span class="lvl ${esc(item.level)}">${esc(item.level)}</span>
        <span>${fmtLogTime(item.timestamp)}</span>
        <span>[${esc(item.category)}]</span>
        <span>${esc(item.logger)}</span>
      </div>
      <div class="log-msg">${esc(item.message)}</div>
    </div>
  `).join('');
}

async function loadOps() {
  const [syncData, bcData] = await Promise.all([
    api('/admin/api/sync/status'),
    api('/admin/api/broadcasts'),
  ]);
  const checksEl = $('#checks-list');
  if (!syncData.checks.length) {
    checksEl.innerHTML = '<p class="muted">История проверок пуста.</p>';
  } else {
    checksEl.innerHTML = syncData.checks.map((c) => `
      <div class="check-row">
        <div class="check-top">
          <span>${c.status === 'success' ? '🟢 Успешно' : '🔴 Ошибка'}</span>
          <span class="muted">${fmtDateTime(c.checkedAt)}</span>
        </div>
        ${c.errorMessage ? `<div class="error-text" style="margin:0">${esc(c.errorMessage)}</div>` : ''}
      </div>
    `).join('');
  }

  const bcEl = $('#broadcasts-list');
  if (!bcData.items.length) {
    bcEl.innerHTML = '<p class="muted">Рассылок ещё не было.</p>';
  } else {
    bcEl.innerHTML = bcData.items.map((b) => `
      <div class="check-row">
        <div class="check-top">
          <span>#${b.id} · ${esc(b.status)} · Доставлено: ${fmtNum(b.sentCount)}</span>
          <span class="muted">${fmtDateTime(b.sentAt || b.createdAt)}</span>
        </div>
        <div>${esc(b.text.slice(0, 220))}${b.text.length > 220 ? '…' : ''}</div>
      </div>
    `).join('');
  }
}

async function loadActiveTab(refresh = false) {
  try {
    if (state.activeTab === 'overview') await loadOverview(refresh);
    else if (state.activeTab === 'charts') await loadCharts();
    else if (state.activeTab === 'users') await loadUsers();
    else if (state.activeTab === 'logs') await loadLogs();
    else if (state.activeTab === 'ops') await loadOps();
  } catch (err) {
    showToast(`Ошибка загрузки: ${err.message}`);
  }
}

function setupAutoRefreshLogs() {
  clearInterval(state.logsTimer);
  state.logsTimer = setInterval(() => {
    if (state.activeTab === 'logs' && $('#logs-autorefresh').checked && state.authHeader) {
      loadLogs().catch(() => {});
    }
  }, 5000);
}

function bindEvents() {
  $('#token-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const token = $('#token-input').value.trim();
    if (!token) return;
    state.authHeader = `Bearer ${token}`;
    try {
      const me = await api('/admin/api/me');
      localStorage.setItem(TOKEN_STORAGE_KEY, token);
      onAuthenticated(me);
    } catch (err) {
      state.authHeader = null;
      showAuthScreen(err.status === 403 ? 'Вход по токену отключён (ADMIN_TOKEN не задан в .env).' : 'Неверный токен.');
    }
  });

  $('#logout-btn').addEventListener('click', () => {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    state.authHeader = null;
    showAuthScreen();
  });

  $('#theme-btn').addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    localStorage.setItem('cpn_admin_theme', next);
  });

  $('#refresh-btn').addEventListener('click', () => loadActiveTab(true));

  $$('.tab').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.activeTab = btn.dataset.tab;
      $$('.tab').forEach((t) => t.classList.toggle('is-active', t === btn));
      $$('.panel').forEach((p) => p.classList.toggle('is-active', p.dataset.panel === state.activeTab));
      loadActiveTab(false);
    });
  });

  $$('#period-group .seg').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.chartDays = Number(btn.dataset.days);
      $$('#period-group .seg').forEach((s) => s.classList.toggle('is-active', s === btn));
      loadCharts();
    });
  });

  let searchDebounce = null;
  $('#users-search').addEventListener('input', () => {
    clearTimeout(searchDebounce);
    searchDebounce = setTimeout(() => { state.usersOffset = 0; loadUsers(); }, 250);
  });
  $('#users-filter').addEventListener('change', () => { state.usersOffset = 0; loadUsers(); });

  $('#logs-level').addEventListener('change', loadLogs);
  $('#logs-category').addEventListener('change', loadLogs);
  let logDebounce = null;
  $('#logs-search').addEventListener('input', () => {
    clearTimeout(logDebounce);
    logDebounce = setTimeout(loadLogs, 250);
  });

  $('#test-alert-btn').addEventListener('click', async () => {
    try {
      const res = await api('/admin/api/logs/test-alert', { method: 'POST' });
      showToast(res.sent ? `Алерт отправлен в Telegram (${res.sent})` : 'Не удалось отправить (проверьте ADMIN_IDS / ADMIN_LOG_CHAT_ID)');
      loadLogs();
    } catch (err) {
      showToast(`Ошибка: ${err.message}`);
    }
  });

  $('#copy-outage-stats-btn')?.addEventListener('click', copyOutageStatsForChannel);
  $('#unmatched-streets-retry').addEventListener('click', loadUnmatchedStreets);
  $$('#outage-period-group .seg').forEach((btn) => {
    btn.addEventListener('click', () => {
      $$('#outage-period-group .seg').forEach((b) => b.classList.toggle('is-active', b === btn));
      state.outageDays = btn.dataset.days;
      loadOutageStats().catch((err) => showToast(`Ошибка: ${err.message}`));
    });
  });
  $$('#outage-kind-group .seg').forEach((btn) => {
    btn.addEventListener('click', () => {
      $$('#outage-kind-group .seg').forEach((b) => b.classList.toggle('is-active', b === btn));
      state.outageKind = btn.dataset.kind;
      renderOutageStats();
    });
  });

  $('#snapshot-btn').addEventListener('click', async () => {
    try {
      await api('/admin/api/snapshot', { method: 'POST' });
      showToast('Снимок метрик сохранён');
      loadOverview(true);
    } catch (err) {
      showToast(`Ошибка: ${err.message}`);
    }
  });

  async function runSync(dryRun) {
    const resEl = $('#sync-result');
    resEl.hidden = false;
    resEl.className = 'notice';
    resEl.textContent = dryRun ? 'Выполняется dry-run проверка…' : 'Выполняется синхронизация…';
    $('#sync-run-btn').disabled = true;
    $('#sync-dry-btn').disabled = true;
    try {
      const r = await api('/admin/api/sync', { method: 'POST', body: JSON.stringify({ dry_run: dryRun }) });
      if (r.error) {
        resEl.className = 'notice err';
        resEl.textContent = `Ошибка: ${r.error}`;
      } else {
        resEl.className = 'notice ok';
        resEl.textContent = `${r.dryRun ? 'Dry-run' : 'Синхронизация'} завершена: объявлений ${r.eventsFound}, участков ${r.segmentsFound}, ${r.dryRun ? `получателей ${r.metrics.recipients}, готово ${r.metrics.ready}, отложено ${r.metrics.deferred}, пропущено ${JSON.stringify(r.metrics.skipped)}` : `уведомлений ${r.notificationsSent}`}.`;
      }
      loadOps();
    } catch (err) {
      resEl.className = 'notice err';
      resEl.textContent = `Ошибка: ${err.message}`;
    } finally {
      $('#sync-run-btn').disabled = false;
      $('#sync-dry-btn').disabled = false;
    }
  }

  $('#sync-run-btn').addEventListener('click', () => runSync(false));
  $('#sync-dry-btn').addEventListener('click', () => runSync(true));

  $('#broadcast-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const text = $('#broadcast-text').value.trim();
    if (!text) return;
    if (!window.confirm('Отправить эту рассылку всем активным пользователям бота?')) return;
    const btn = $('#broadcast-send-btn');
    const resEl = $('#broadcast-result');
    btn.disabled = true;
    resEl.hidden = false;
    resEl.className = 'notice';
    resEl.textContent = 'Отправка рассылки…';
    try {
      const r = await api('/admin/api/broadcasts', { method: 'POST', body: JSON.stringify({ text }) });
      resEl.className = 'notice ok';
      resEl.textContent = `Рассылка #${r.id} отправлена: доставлено ${r.sentCount}, ошибок ${r.failedCount} (деактивировано ${r.deactivatedCount}).`;
      $('#broadcast-text').value = '';
      loadOps();
    } catch (err) {
      resEl.className = 'notice err';
      resEl.textContent = `Ошибка рассылки: ${err.message}`;
    } finally {
      btn.disabled = false;
    }
  });
}

initTheme();
bindEvents();
setupAutoRefreshLogs();
tryAuthenticate();
