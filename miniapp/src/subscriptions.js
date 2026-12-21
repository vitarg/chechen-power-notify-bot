import './subscriptions.css';
import {formatCheckTime, formatDate, isDateKey, outageTime, todayInGrozny} from './dates.js';
import {buildZoneTree} from './zone-tree.js';
import {placeLabel, searchZones} from './zone-search.js';
import {icon, scenery} from './subscription-art.js';
import {moscowClock, planFor} from './subscription-schedule.js';
import {loadSchedule} from './schedule.js';

const PAGE_SIZE = 60;
const FILTERS = [['all', 'Все'], ['district', 'Районы'], ['settlement', 'Города и сёла'], ['street', 'Улицы']];
const plurals = new Intl.PluralRules('ru');

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(label, className, action) {
  const node = element('button', className, label);
  node.type = 'button';
  node.addEventListener('click', action);
  return node;
}

function failure(error, fallback) {
  return error.status === 401 ? 'Для повторного входа откройте приложение заново из чата с ботом в Telegram.' : fallback;
}

function tap(name, label, action, size = 22) {
  const control = button('', 'tap', action);
  control.append(icon(name, size));
  control.setAttribute('aria-label', label);
  return control;
}

function heading(text, count) {
  const row = element('div', 'sheading');
  const title = element('h2', '', text);
  if (count != null) title.append(element('span', 'count', ' · ' + count));
  row.append(title);
  return row;
}

function words(title, detail) {
  const node = element('span', 'words');
  node.append(element('strong', '', title));
  if (detail) node.append(element('small', '', detail));
  return node;
}

function lead(name) {
  const node = element('span', 'lead');
  node.append(icon(name, 21));
  return node;
}

function hint(message) {
  return element('p', 'hint', message);
}

function retryBlock(message, retry, unauthorized = false) {
  const block = element('div', 'retry');
  block.setAttribute('role', 'alert');
  const text = hint(message);
  if (unauthorized) {
    const link = element('a', '', 'Открыть бота');
    link.href = 'https://t.me/chechen_energy_notify_bot';
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    text.append(' ', link);
  }
  block.append(text, button('Повторить', 'action', retry));
  return block;
}

function choice(title, selected, action, note) {
  const option = button('', 'setting', action);
  option.setAttribute('aria-pressed', String(selected));
  option.append(words(title, note));
  if (selected) option.append(icon('check', 22, 2.3));
  return option;
}

function searchState() {
  return {query: '', kind: 'all', scroll: 0, limit: PAGE_SIZE};
}

export function installSubscriptions({
  root, demo, load, getCached, onChange, subscribe, unsubscribe, setDistrictMode,
  loadOutageStats, loadSettings, updateSettings, onClose, onNavigate, onOpenAdmin,
}) {
  root.classList.add('subscriptions');
  const content = element('main', 'subscriptions-content');

  const header = element('header', 'head');
  const title = element('h1', '', 'Мои подписки');
  title.tabIndex = -1;
  const actions = element('div', 'flex');
  actions.append(tap('map', 'Открыть карту', close));
  if (loadSettings) actions.append(tap('bell', 'Настройки уведомлений', openSettings, 23));
  header.append(title, actions);
  const adminButton = button('Админка', 'linebtn', () => onOpenAdmin?.());
  adminButton.hidden = true;
  const home = searchState();
  const bar = element('div', 'bar');
  const add = button('Добавить', 'primary', () => openPanel('picker'));
  add.prepend(icon('plus', 18, 2.3));
  add.setAttribute('aria-label', 'Добавить место из каталога');
  const tabs = element('div', 'filters');
  tabs.setAttribute('role', 'group');
  tabs.setAttribute('aria-label', 'Тип места');
  const feed = element('div', 'flow feed');
  const batch = element('div', 'batch');
  const notice = element('div', 'toast');
  notice.setAttribute('role', 'status');
  bar.append(searchField(home), add);
  content.append(header, bar, tabs, feed, batch, notice);
  const panel = element('dialog');
  panel.setAttribute('aria-labelledby', 'subscriptions-panel-title');
  const surface = element('div', 'sheet-surface');
  const list = element('div', 'sheetbody');
  panel.append(surface);
  root.replaceChildren(content, panel);
  const statsDialog = element('dialog', 'subscriptions-card subscriptions-stats-dialog');
  statsDialog.setAttribute('aria-labelledby', 'zone-stats-heading');
  document.body.append(statsDialog);

  let data;
  let catalog = new Map();
  let tree = buildZoneTree([]);
  let generation = 0;
  let saved = new Map();
  let noticeTimer;
  let schedule;
  let scheduleRequest;
  let refreshAt;
  let editing = false;
  const picked = new Set();
  const stack = [];
  const top = () => stack.at(-1);
  const changes = new Map();
  let statsDays = '30';
  let statsKind = 'districts';
  let statsData = null;
  let statsLoading = false;
  let statsError = false;
  let settingsData = null;
  let settingsBusy = false;
  let settingsError;

  function close() {
    generation++;
    scheduleRequest?.abort();
    root.hidden = true;
    hideNotice();
    onClose();
  }

  function back() {
    if (statsDialog.open) return statsDialog.close();
    if (root.hidden) return;
    if (top()?.query) return clearSearch(top());
    if (top()) return closePanel();
    if (home.query) return clearSearch(home);
    if (editing) return setEditing(false);
    close();
  }

  panel.addEventListener('cancel', event => {
    event.preventDefault();
    back();
  });
  panel.addEventListener('click', event => {
    if (event.target === panel && event.clientY < panel.getBoundingClientRect().top) closePanel(true);
  });
  root.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !panel.open && (home.query || editing)) {
      event.preventDefault();
      back();
    }
  });
  statsDialog.addEventListener('close', onNavigate);

  function hideNotice() {
    clearTimeout(noticeTimer);
    notice.replaceChildren();
  }

  function showNotice(message, undo) {
    hideNotice();
    notice.append(element('span', '', message));
    if (undo) notice.append(button('Вернуть', '', () => {
      hideNotice();
      undo();
    }));
    else notice.append(tap('close', 'Скрыть сообщение', hideNotice, 18));
    noticeTimer = setTimeout(hideNotice, undo ? 8000 : 4500);
  }

  const QUIET_PRESETS = [
    ['Выкл.', null, null],
    ['22:00–08:00', 22, 8],
    ['23:00–07:00', 23, 7],
    ['21:00–09:00', 21, 9],
  ];

  function renderStatsDialog() {
    const heading = element('h2', '', 'Частые отключения');
    heading.id = 'zone-stats-heading';
    const sub = element(
      'p',
      'subscriptions-muted',
      statsData
        ? `По объявлениям Чеченэнерго · участков: ${statsData.totalSegments}, дней: ${statsData.totalOutageDays}`
        : 'Рейтинг мест по сохранённым объявлениям Чеченэнерго'
    );

    const periodRow = element('div', 'subscriptions-stats-chips');
    for (const [value, label] of [['30', '30 дней'], ['90', '90 дней'], ['all', 'Всё время']]) {
      const chip = button(label, 'subscriptions-filter' + (statsDays === value ? ' is-active' : ''), () => {
        if (statsDays === value) return;
        statsDays = value;
        fetchStats();
      });
      chip.disabled = statsLoading;
      periodRow.append(chip);
    }

    const kindRow = element('div', 'subscriptions-stats-chips');
    for (const [value, label] of [['districts', 'Районы'], ['settlements', 'Нас. пункты'], ['streets', 'Улицы Грозного']]) {
      const chip = button(label, 'subscriptions-filter' + (statsKind === value ? ' is-active' : ''), () => {
        if (statsKind === value) return;
        statsKind = value;
        renderStatsDialog();
      });
      kindRow.append(chip);
    }

    const body = element('div', 'subscriptions-stats-list');
    if (statsLoading && !statsData) {
      body.append(element('p', 'subscriptions-muted', 'Загружаем статистику…'));
    } else if (statsError && !statsData) {
      body.append(element('p', 'subscriptions-muted', 'Не удалось загрузить статистику.'));
    } else {
      const items = statsData?.[statsKind] || [];
      if (!items.length) {
        body.append(element('p', 'subscriptions-muted', 'За выбранный период данных пока нет.'));
      } else {
        const maxOutages = items[0].outages || 1;
        const savedKeys = new Set((data?.subscriptions || []).map(item => item.key));
        for (let i = 0; i < items.length; i++) {
          const item = items[i];
          const row = element('div', 'subscriptions-stat-row');
          const top = element('div', 'subscriptions-stat-top');
          const nameSpan = element('span', 'subscriptions-stat-name', `${i + 1}. ${item.name}`);
          const hours = Number(item.totalHours || 0).toLocaleString('ru-RU', {maximumFractionDigits: 1});
          const valSpan = element('span', 'subscriptions-stat-val', `${item.outages} откл. · ${hours} ч`);
          top.append(nameSpan, valSpan);

          const track = element('div', 'subscriptions-stat-track');
          const fill = element('div', 'subscriptions-stat-fill');
          fill.style.width = `${Math.max(5, Math.round((item.outages / maxOutages) * 100))}%`;
          track.append(fill);
          row.append(top, track);

          const zone = catalog.get(item.key);
          if (zone) {
            if (savedKeys.has(zone.key)) {
              row.append(element('span', 'subscriptions-stat-badge', '✓ В ваших подписках'));
            } else {
              const state = changes.get(zone.key);
              const addBtn = button(state?.pending || (state?.retry ? 'Повторить' : '+ Подписаться'),
                'subscriptions-stat-add', state?.retry || (() => change(zone, 'add')));
              addBtn.disabled = Boolean(state?.pending);
              if (state?.message) row.append(element('p', 'subscriptions-error', state.message));
              row.append(addBtn);
            }
          }
          body.append(row);
        }
      }
    }

    statsDialog.replaceChildren(
      heading,
      sub,
      periodRow,
      kindRow,
      body,
      button('Закрыть', 'subscriptions-primary', () => statsDialog.close())
    );
  }

  async function fetchStats() {
    if (!loadOutageStats) return;
    statsLoading = true;
    statsError = false;
    renderStatsDialog();
    try {
      statsData = await loadOutageStats(statsDays);
    } catch {
      statsError = true;
    } finally {
      statsLoading = false;
      if (statsDialog.open) renderStatsDialog();
    }
  }

  async function openStats() {
    if (!loadOutageStats) return;
    renderStatsDialog();
    if (!statsDialog.open) statsDialog.showModal();
    onNavigate();
    fetchStats();
    const snapshot = getCached();
    if (snapshot) setData(snapshot);
    else {
      try {
        setData(await load());
      } catch {
        // The public ranking is also available outside Telegram.
      }
    }
    if (statsDialog.open) renderStatsDialog();
  }

  function setData(snapshot) {
    if (data?.zones !== snapshot.zones) {
      tree = buildZoneTree(snapshot.zones);
      catalog = new Map(snapshot.zones.map(zone => [zone.key, zone]));
    }
    data = snapshot;
    saved = new Map(snapshot.subscriptions.map(item => [item.key, item]));
    for (const key of picked) if (!saved.has(key)) picked.delete(key);
    for (const [key, state] of changes) {
      if (!state.retry) continue;
      const item = saved.get(key);
      if (state.operation === 'remove' ? !item : item && (!state.mode || item.districtMode === state.mode)) {
        changes.delete(key);
      }
    }
  }

  onChange(next => {
    if (!data) return;
    setData(next);
    redraw();
  });

  window.addEventListener('online', () => {
    if (Array.from(changes.values()).some(state => state.retry)) load().catch(() => {});
    if (!root.hidden && schedule?.error) refreshPlan();
  });

  function loadError(error) {
    data = null;
    bar.hidden = tabs.hidden = batch.hidden = true;
    feed.replaceChildren(retryBlock(failure(error, 'Не удалось загрузить подписки.'), refresh, error.status === 401));
    onNavigate();
  }

  async function refresh() {
    const current = ++generation;
    data = null;
    bar.hidden = tabs.hidden = batch.hidden = true;
    feed.replaceChildren(hint('Загружаем подписки…'));
    onNavigate();
    try {
      const result = await load();
      if (generation !== current) return;
      setData(result);
      bar.hidden = false;
      redraw();
    } catch (error) {
      if (generation !== current) return;
      loadError(error);
    }
  }

  async function refreshPlan() {
    const date = todayInGrozny();
    scheduleRequest?.abort();
    const current = new AbortController();
    scheduleRequest = current;
    const timeout = setTimeout(() => current.abort(), 15000);
    if (schedule?.date !== date || schedule.error) {
      schedule = {date, loading: true};
      redraw();
    }
    try {
      const result = await loadSchedule(date, {today: date, demo, signal: current.signal});
      if (scheduleRequest !== current || root.hidden) return;
      schedule = result;
    } catch (error) {
      if (scheduleRequest !== current || root.hidden) return;
      schedule = {date, error: true, updatedAt: error.updatedAt};
    } finally {
      clearTimeout(timeout);
      if (scheduleRequest === current) scheduleRequest = null;
    }
    refreshAt = Date.parse(schedule.nextCheckAt) || Date.now() + (schedule.error ? 60000 : 300000);
    redraw();
  }

  function refreshAfterResume(resumed = false) {
    if (root.hidden || !data || document.hidden || scheduleRequest) return;
    if (schedule?.date !== todayInGrozny() || resumed || Date.now() >= refreshAt) refreshPlan();
    else if (!home.query && !editing && saved.size) renderHome();
  }

  function redraw() {
    if (statsDialog.open) renderStatsDialog();
    if (root.hidden) return;
    if (data) renderHome();
    if (top()) renderPanelBody();
  }

  function overlap(zone) {
    const district = zone.kind === 'street' && tree.cityDistrictsById.get(zone.groupId)?.zone;
    return district && saved.has(district.key);
  }

  // The zone API verifies ambiguous replies with a fresh GET and publishes
  // confirmed changes through onChange. Keep failures local to their keys.
  async function write(zone, operation, mode) {
    const {key} = zone;
    const state = {pending: 'Сохраняем…'};
    changes.set(key, state);
    const onCheck = () => {
      state.pending = 'Проверяем…';
      redraw();
    };
    try {
      let result;
      if (operation === 'remove') result = await unsubscribe(key, {onCheck});
      else if (operation === 'mode') result = await setDistrictMode(key, mode, {onCheck});
      else result = await subscribe(key, {districtMode: mode, onCheck});
      changes.delete(key);
      return {zone, mode, backfillPending: result.backfillPending};
    } catch (error) {
      changes.delete(key);
      if (error.status === 404 || error.status === 409) return {zone, stale: true};
      const verb = operation === 'remove' ? 'отписаться' : operation === 'mode' ? 'изменить настройку' : 'подписаться';
      const message = failure(error, navigator.onLine
        ? 'Не удалось ' + verb + '.'
        : 'Нет связи. Проверим подписку, когда интернет появится.');
      const retry = () => change(zone, operation, mode);
      changes.set(key, {message, retry, operation, mode, unauthorized: error.status === 401});
      return {zone, error};
    }
  }

  function change(zone, operation, mode) {
    return changeMany([{zone, mode}], operation);
  }

  async function changeMany(items, operation) {
    const targets = items.filter(({zone}) => !changes.get(zone.key)?.pending &&
      (operation !== 'restore' || !saved.has(zone.key)));
    if (!targets.length) return;
    const view = top();
    const current = generation;
    const tasks = targets.map(({zone, mode}) => write(zone, operation, mode));
    redraw();
    const results = await Promise.all(tasks);
    const done = results.filter(item => !item.error && !item.stale);
    const stale = results.some(item => item.stale);
    if (stale && current === generation) {
      if (view?.type === 'place' && top() === view) closePanel();
      try {
        await load();
      } catch (error) {
        if (current === generation && !root.hidden) {
          closePanel(true);
          loadError(error);
        }
      }
    }
    if (!root.hidden && current === generation) {
      if (view?.type === 'place' && top() === view && operation !== 'mode' &&
          done.some(({zone}) => zone.key === view.key)) closePanel();
      const warnings = [];
      if (stale) warnings.push('Список мест изменился. Выберите место ещё раз.');
      if (done.some(item => item.backfillPending)) {
        warnings.push('Изменения сохранены. Уже известные отключения не удалось отправить в чат.');
      }
      if (operation === 'remove' && done.length) {
        const count = done.length;
        const forms = {one: 'место', few: 'места', many: 'мест'};
        const label = count === 1 ? placeLabel(done[0].zone).name + ' · подписка отменена'
          : 'Удалено ' + count + ' ' + forms[plurals.select(count)];
        if (done.some(({zone}) => overlap(zone))) warnings.push('Подписка на район осталась.');
        if (results.some(item => item.error)) warnings.push('Не все места удалены.');
        showNotice([label, ...warnings].join(' '), () => changeMany(done, 'restore'));
      } else if (warnings.length) showNotice(warnings.join(' '));
      else if (operation === 'restore' && done.length) {
        showNotice(done.length === 1 ? 'Подписка восстановлена' : 'Восстановлено подписок · ' + done.length);
      } else if (operation === 'add' && done.length) {
        showNotice('Подписка оформлена · ' + placeLabel(done[0].zone).name);
      }
      if (results.some(item => item.error)) {
        feed.scrollTop = 0;
        if (top() === view) list.scrollTop = 0;
      }
    }
    redraw();
  }

  function changeErrors(container, onlyKey) {
    for (const [key, state] of changes) {
      if (!state.retry || (onlyKey && key !== onlyKey)) continue;
      const name = catalog.get(key)?.name || saved.get(key)?.name;
      const block = retryBlock([name, state.message].filter(Boolean).join(' · '), state.retry, state.unauthorized);
      block.append(button('Скрыть', 'action', () => {
        changes.delete(key);
        redraw();
      }));
      container.append(block);
    }
  }

  function subtitle(zone) {
    const {name, detail} = placeLabel(zone);
    if (zone.kind === 'district' || zone.districtMode) {
      const mode = saved.get(zone.key)?.districtMode;
      return (zone.groupId === 'грозный' ? 'Грозный · ' : '') +
        (mode === 'full' ? 'Только весь район' : 'Все отключения');
    }
    if (zone.kind === 'settlement' && name === 'Грозный') return 'Если в объявлении указан город';
    if (zone.kind === 'settlement' && name === 'Аргун') return 'Городской округ Аргун';
    return detail || (zone.kind === 'settlement' ? 'Населённый пункт' : 'Ориентир из объявления');
  }

  function placeRow(zone, quick, events = []) {
    const {name} = placeLabel(zone);
    const subscription = saved.get(zone.key);
    const pending = changes.get(zone.key)?.pending;
    const event = events.find(item => item.current) || events[0];
    const row = element('div', event && !event.current ? 'entry later' : 'entry');
    const details = () => openPanel('place', {key: zone.key, mode: 'all'});
    const info = button('', 'info', details);
    const text = words(name, event && zone.kind === 'district' ? '' : subtitle(zone));
    info.append(lead(event ? (event.current ? 'bolt' : 'clock') : zone.kind || 'zone'), text);
    if (event) {
      const more = events.length > 1 ? 'Ещё ' + (events.length - 1) : '';
      text.append(element('small', 'when', [event.label, event.scope, more].filter(Boolean).join(' · ')));
    }
    const label = subscription ? (quick ? 'Отписаться' : 'Настроить подписку') : 'Подписаться';
    const action = button('', subscription ? 'tap selected' : 'tap', () => {
      if (subscription && !quick) return details();
      change(zone, subscription ? 'remove' : 'add', subscription?.districtMode);
    });
    action.dataset.zoneKey = zone.key;
    action.setAttribute('aria-label', (pending || label) + ' · ' + zone.name);
    action.disabled = Boolean(pending);
    const box = element('span', 'box');
    box.append(pending ? '…' : icon(subscription ? (quick ? 'minus' : 'check') : 'plus', 18, 2.25));
    action.append(box);
    row.append(info, action);
    return row;
  }

  function places(container, zones, view, label) {
    if (!zones.length) return;
    if (label) container.append(heading(label));
    const group = element('div', 'group');
    for (const zone of zones.slice(0, view.limit)) group.append(placeRow(zone, view === home));
    container.append(group);
    if (zones.length > view.limit) {
      container.append(button('Показать ещё', 'linebtn', () => {
        view.limit += PAGE_SIZE;
        if (view === home) renderHome();
        else renderPanelBody();
      }));
    }
  }

  function suggestions(container, view) {
    const popular = (data.popular || []).map(item => catalog.get(item.key))
      .filter(zone => zone && !saved.has(zone.key)).slice(0, 5);
    if (!popular.length) return;
    const section = element('section', 'suggestions');
    places(section, popular, view, 'Часто выбирают');
    container.append(section);
  }

  function searchField(view) {
    const field = element('div', 'search');
    const input = element('input');
    input.type = 'search';
    input.placeholder = view === home ? 'Найти место' : 'Город, район, село или улица';
    input.setAttribute('aria-label', 'Найти город, район, село или улицу');
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.enterKeyHint = 'search';
    input.value = view.query;
    input.addEventListener('input', () => {
      const container = view === home ? feed : list;
      if (!input.value.trim()) return clearSearch(view);
      if (!view.query) view.beforeSearch = {limit: view.limit, scroll: container.scrollTop};
      view.query = input.value;
      view.limit = PAGE_SIZE;
      if (view === home) setEditing(false);
      else renderPanelBody();
      container.scrollTop = 0;
    });
    field.append(icon('search', 21, 2), input, tap('close', 'Очистить поиск', () => {
      clearSearch(view);
      input.focus({preventScroll: true});
    }, 19));
    return field;
  }

  function clearSearch(view) {
    const main = view === home;
    const container = main ? feed : list;
    (main ? bar : surface).querySelector('input').value = '';
    view.query = '';
    view.kind = 'all';
    view.limit = view.beforeSearch?.limit || PAGE_SIZE;
    if (main) renderHome();
    else renderPanelBody();
    container.scrollTop = view.beforeSearch?.scroll || 0;
    onNavigate();
  }

  function results(container, view, node) {
    const pool = node?.streets || (node
      ? [node.primaryZone, ...node.settlements, ...node.cityDistricts.flatMap(d => [d.zone, ...d.streets])].filter(Boolean)
      : data.zones);
    const {items, house} = searchZones(view.kind === 'all' ? pool : pool.filter(z => z.kind === view.kind), view.query);
    if (!items.length) {
      const empty = element('div', 'emptysearch');
      empty.setAttribute('role', 'status');
      empty.append(icon('search', 36), element('h2', '', 'Ничего не нашли'),
        hint(node ? 'В этом списке совпадений нет.' : 'Проверьте название или очистите поиск.'));
      if (node) empty.append(button('Искать по всей Чечне', 'action', () => {
        openPanel('picker', {query: view.query});
      }));
      empty.append(button('Сбросить поиск', 'action', () => clearSearch(view)));
      container.append(empty);
      return;
    }
    if (house) container.append(hint('Подписка действует на всю улицу. Выберите нужный район.'));
    places(container, items, view, 'Найдено · ' + items.length);
  }

  function folders(nodes, label) {
    const group = element('div', 'group browse');
    for (const node of nodes) {
      const row = element('div', 'entry');
      const control = button('', 'info', () => openPanel('picker', {id: node.id}));
      const detail = node.id === 'грозный' ? 'Районы, улицы и пригороды'
        : node.streets ? 'Улиц · ' + node.streets.length : '';
      control.append(words(node.name, detail), icon('next', 16, 2.1));
      row.append(control);
      group.append(row);
    }
    list.append(heading(label), group);
  }

  function picker(view) {
    const node = tree.cityDistrictsById.get(view.id) || tree.byId.get(view.id);
    if (view.query) return results(list, view, node);
    if (node?.streets) {
      places(list, [node.zone], view, 'Подписка');
      list.append(hint('Бот сообщит об отключениях на улице и во всём её районе.'));
      places(list, node.streets, view, 'Улицы');
    } else if (node) {
      if (node.primaryZone) places(list, [node.primaryZone], view, 'Подписка');
      if (node.cityDistricts.length) folders(node.cityDistricts, 'Районы Грозного');
      places(list, node.settlements, view, node.id === 'грозный' ? 'Пригороды и посёлки' : 'Населённые пункты');
    } else if (tree.territories.length) {
      suggestions(list, view);
      folders(tree.territories, 'Города и районы');
      places(list, tree.otherZones, view, 'Из объявлений');
    } else if (data.zones.length) places(list, data.zones, view);
    else list.append(hint('Пока нет мест для выбора. Попробуйте позже.'));
  }

  function setEditing(value) {
    editing = value;
    picked.clear();
    renderHome();
    onNavigate();
  }

  function batchRow(zone) {
    const row = button('', 'entry batchitem', () => {
      if (picked.has(zone.key)) picked.delete(zone.key);
      else picked.add(zone.key);
      renderHome();
    });
    row.disabled = Boolean(changes.get(zone.key)?.pending);
    row.setAttribute('aria-pressed', String(picked.has(zone.key)));
    const info = element('span', 'info');
    info.append(lead(zone.kind || 'zone'), words(placeLabel(zone).name, subtitle(zone)));
    const tick = element('span', 'tick');
    if (picked.has(zone.key)) tick.append(icon('check', 16, 2.7));
    row.append(info, tick);
    return row;
  }

  function renderBatch() {
    const remove = button('Отписаться', 'primary', () => {
      const items = Array.from(picked, key => ({zone: catalog.get(key) || saved.get(key), mode: saved.get(key)?.districtMode}));
      setEditing(false);
      changeMany(items, 'remove');
    });
    remove.prepend(icon('trash', 19));
    remove.disabled = !picked.size;
    batch.replaceChildren(element('span', '', 'Выбрано · ' + picked.size), remove);
  }

  function status(complete) {
    if (schedule.loading) return 'Проверяем график…';
    if (schedule.error || !complete) {
      const updated = formatCheckTime(schedule.updatedAt);
      const message = schedule.error ? 'Не удалось проверить график' : 'Данные неполные';
      return updated ? message + ' · Последняя проверка ' + updated : message;
    }
    return '';
  }

  function forecast() {
    const banner = button('', 'panorama forecast', () => openPanel('source'));
    const title = element('span', 'title', 'График на сегодня');
    title.append(icon('info', 16, 1.9));
    const updated = new Date(schedule.updatedAt);
    let meta = 'Время московское';
    if (demo) meta = 'Демоданные · МСК';
    else if (schedule.updatedAt && Number.isFinite(updated.getTime())) {
      meta = todayInGrozny(updated) === schedule.date
        ? 'Обновлено в ' + moscowClock.format(updated) + ' МСК'
        : formatCheckTime(schedule.updatedAt);
    }
    banner.append(title, element('span', 'meta', meta), scenery());
    return banner;
  }

  function renderPlaces() {
    if (!saved.size) {
      const welcome = element('section', 'panorama welcome');
      welcome.append(element('h2', '', 'Добавьте первое место'),
        element('p', '', 'Нажмите «+» у нужного места. Бот сообщит в Telegram о плановых отключениях света.'), scenery());
      feed.append(welcome);
      return;
    }
    const title = heading('Мои места', saved.size);
    if (saved.size > 1 || editing) {
      title.append(button(editing ? 'Готово' : 'Выбрать', 'action', () => setEditing(!editing)));
    }
    feed.append(title);
    const entries = savedPlans();
    const planned = entries.filter(entry => entry.events.length)
      .sort((a, b) => a.events[0].start.localeCompare(b.events[0].start));
    const other = entries.filter(entry => !entry.events.length);
    const personal = element('div', 'group personal');
    if (editing) {
      for (const {zone} of [...planned, ...other]) personal.append(batchRow(zone));
      feed.append(personal);
      renderBatch();
      return;
    }
    const complete = entries.every(entry => entry.complete);
    const group = element('div', 'group schedule');
    group.append(forecast());
    if (schedule.loading) group.append(element('p', 'noplans', status(complete)));
    else if (!complete) group.append(retryBlock(status(complete), refreshPlan));
    else if (!planned.length) group.append(element('p', 'noplans', 'На сегодня по вашим подпискам объявлений нет.'));
    for (const {zone, events} of planned) group.append(placeRow(zone, true, events));
    feed.append(group);
    if (!other.length) return;
    if (planned.length) {
      const section = heading(complete ? 'Без объявлений на сегодня' : 'Другие места', other.length);
      section.classList.add('subheading');
      feed.append(section);
    }
    for (const {zone} of other) personal.append(placeRow(zone, true));
    feed.append(personal);
  }

  function renderHome() {
    if (!data) return;
    const scroll = feed.scrollTop;
    const focused = feed.contains(document.activeElement) && document.activeElement.dataset.zoneKey;
    feed.replaceChildren();
    tabs.hidden = !home.query;
    add.hidden = Boolean(home.query);
    batch.hidden = !editing;
    changeErrors(feed);
    if (home.query) {
      tabs.replaceChildren(...FILTERS.map(([kind, label]) => {
        const tab = button(label, '', () => {
          home.kind = kind;
          home.limit = PAGE_SIZE;
          renderHome();
          feed.scrollTop = 0;
        });
        tab.setAttribute('aria-pressed', String(home.kind === kind));
        return tab;
      }));
      results(feed, home);
    } else {
      renderPlaces();
      if (!editing && saved.size <= 3) suggestions(feed, home);
    }
    feed.scrollTop = scroll;
    if (focused) {
      const next = Array.from(feed.querySelectorAll('[data-zone-key]')).find(n => n.dataset.zoneKey === focused);
      next?.focus({preventScroll: true});
    }
  }

  function savedPlans() {
    return Array.from(saved.values(), item => {
      const zone = catalog.get(item.key) || item;
      return {zone, ...planFor(zone, item.districtMode, schedule)};
    });
  }

  function showSource() {
    const source = element('div', 'quote');
    const updated = formatCheckTime(schedule.updatedAt);
    source.append(element('p', '', demo ? 'Демонстрационное расписание' : 'Чеченэнерго'));
    if (updated) source.append(element('p', 'sub', 'Обновлено ' + updated));
    const message = status(savedPlans().every(plan => plan.complete));
    if (message) source.append(hint(message));
    list.append(source,
      hint('Время работ в объявлении ориентировочное. По графику нельзя узнать, есть ли сейчас свет в доме.'),
      hint('Учитываем выбранные места и режим подписки на каждый район. Одно объявление может относиться к нескольким местам.'));
    const refresh = button('Обновить график', 'linebtn', refreshPlan);
    refresh.disabled = Boolean(scheduleRequest);
    list.append(refresh);
  }

  function showPlace(view) {
    const subscription = saved.get(view.key);
    const zone = catalog.get(view.key) || subscription;
    if (!zone) return list.append(hint('Место больше не доступно.'));
    const district = zone.kind === 'district' || subscription?.districtMode;
    const mode = subscription?.districtMode || view.mode;
    const pending = changes.get(view.key)?.pending;
    const {name, detail} = placeLabel(zone);
    if (detail) list.append(element('p', 'sub', detail));
    const {events, complete} = planFor(zone, mode, schedule);
    const quote = element('div', 'quote');
    quote.append(element('p', 'sub', demo ? 'Пример графика на сегодня' : 'График на сегодня'));
    if (schedule.loading) quote.append(hint(status(complete)));
    else if (!complete) quote.append(retryBlock(status(complete), refreshPlan));
    else if (!events.length) quote.append(element('p', '', 'По этой подписке объявлений на сегодня нет.'));
    for (const {item, label, scope} of events) {
      quote.append(element('span', 'when', label + ' МСК'), element('p', '', item.title));
      if (scope && (item.restrictions || item.matchReasons?.[zone.key]) && !item.title.includes(scope)) {
        quote.append(hint(scope));
      }
      if (/^https?:\/\//i.test(item.sourceUrl || '')) {
        const link = element('a', 'sub', 'Открыть объявление');
        link.href = item.sourceUrl;
        link.rel = 'noopener noreferrer';
        link.target = '_blank';
        quote.append(link);
      }
    }
    list.append(quote);
    if (district) {
      const group = element('div', 'group');
      for (const [value, title, note] of [
        ['all', 'Обо всех отключениях', 'Даже если работы затронут только часть района'],
        ['full', 'Только весь район', 'Если работы запланированы во всём районе']
      ]) {
        const option = choice(title, mode === value, () => {
          if (mode === value) return;
          if (subscription) change(zone, 'mode', value);
          else {
            view.mode = value;
            renderPanelBody();
          }
        }, note);
        option.disabled = Boolean(pending);
        group.append(option);
      }
      list.append(heading('Когда сообщать'), group);
    } else if (zone.kind === 'street') {
      list.append(hint('Бот сообщит о работах на этой улице и о полном отключении её района. Выбрать отдельный дом нельзя.'));
      if (overlap(zone)) list.append(hint('Отдельная подписка на район сохранится, даже если отписаться от улицы.'));
    } else if (zone.kind === 'settlement') {
      list.append(hint(name === 'Грозный'
        ? 'Бот напишет, если в объявлении указан сам город. Для своей улицы оформите отдельную подписку.'
        : 'Бот напишет, если в объявлении упомянут этот населённый пункт.'));
    } else list.append(hint('Бот напишет, если в объявлении упомянут этот ориентир.'));
    const control = subscription
      ? button(pending || 'Отписаться', 'linebtn danger', () => change(zone, 'remove', subscription.districtMode))
      : button(pending || 'Подписаться', 'primary', () => change(zone, 'add', district ? mode : undefined));
    if (subscription) control.prepend(icon('trash', 19));
    control.disabled = Boolean(pending);
    list.append(control);
    const example = zone.example;
    if (example?.text?.trim()) {
      const details = element('details', 'example');
      const date = isDateKey(example.date) ? formatDate(example.date, true) + ' ' + example.date.slice(0, 4) : '';
      const time = outageTime(example.start, example.end, example.durationText)?.label;
      details.append(element('summary', '', 'Пример из объявления'),
        element('p', 'sub', [date, time].filter(Boolean).join(' · ')), element('p', '', example.text));
      list.append(details);
    }
  }

  function openSettings() {
    openPanel('settings');
    if (!settingsBusy) requestSettings();
  }

  async function requestSettings(patch) {
    if (settingsBusy) return;
    const view = top();
    settingsBusy = true;
    settingsError = null;
    renderPanelBody();
    try {
      const result = await (patch ? updateSettings(patch) : loadSettings());
      if (!result?.settings) throw new Error('Invalid settings response');
      settingsData = result.settings;
      if (patch && top() === view && view.type === 'quiet') closePanel();
    } catch (error) {
      settingsError = {error, patch};
    } finally {
      settingsBusy = false;
      if (top()) renderPanelBody();
    }
  }

  function showSettings(quiet) {
    if (settingsError) {
      const {error, patch} = settingsError;
      const message = patch ? 'Не удалось сохранить настройки.' : 'Не удалось загрузить настройки.';
      list.append(retryBlock(failure(error, message), () => requestSettings(patch), error.status === 401));
    }
    if (settingsBusy && !settingsData) list.append(hint('Загружаем настройки…'));
    if (settingsData) {
      const {remindersEnabled, quietHoursStart, quietHoursEnd} = settingsData;
      const active = QUIET_PRESETS.find(([, start, end]) => quietHoursStart === start && quietHoursEnd === end);
      const group = element('div', 'group');
      if (quiet) {
        for (const preset of QUIET_PRESETS) {
          const [label, start, end] = preset;
          const option = choice(label, active === preset, () => {
            if (active === preset) closePanel();
            else requestSettings({quietHoursStart: start, quietHoursEnd: end});
          });
          option.disabled = settingsBusy;
          group.append(option);
        }
        list.append(group, hint('С 23:00 до 08:00 МСК и в выбранные часы все сообщения об отключениях приходят без звука, включая изменения на сегодня.'));
        return;
      }
      const reminder = button('', 'setting', () => requestSettings({remindersEnabled: !remindersEnabled}));
      reminder.setAttribute('role', 'switch');
      reminder.setAttribute('aria-checked', String(remindersEnabled));
      reminder.append(lead('sun'), words('Утреннее напоминание'), element('span', 'switch'));
      const hours = button('', 'setting', () => openPanel('quiet'));
      const hour = value => String(value).padStart(2, '0') + ':00';
      const range = active?.[0] || hour(quietHoursStart) + '–' + hour(quietHoursEnd);
      hours.append(lead('moon'), words('Тихие часы'), element('span', 'value', range), icon('next', 16));
      reminder.disabled = hours.disabled = settingsBusy;
      group.append(reminder, hours);
      list.append(group, hint(remindersEnabled
        ? 'В день планового отключения бот напомнит о нём в 08:00 по Москве.'
        : 'Утренние напоминания выключены. Объявления об отключениях по-прежнему будут приходить в Telegram.'),
        hint('Тихие часы и напоминания действуют для всех ваших мест.'));
    }
    list.append(adminButton);
  }

  function renderPanelBody() {
    const view = top();
    const scroll = list.scrollTop;
    list.replaceChildren();
    if (view.type === 'settings' || view.type === 'quiet') showSettings(view.type === 'quiet');
    else if (view.type === 'source') showSource();
    else if (data) {
      changeErrors(list, view.key);
      if (view.type === 'picker') picker(view);
      else showPlace(view);
    }
    list.scrollTop = scroll;
  }

  function renderPanel() {
    const view = top();
    if (!view) {
      panel.close();
      content.append(notice);
      onNavigate();
      return;
    }
    const picker = view.type === 'picker';
    const titles = {settings: 'Уведомления', quiet: 'Тихие часы', source: 'О графике', picker: 'Добавить место'};
    let label = titles[view.type];
    if (view.id) label = (tree.cityDistrictsById.get(view.id) || tree.byId.get(view.id))?.name || label;
    if (view.type === 'place') label = placeLabel(catalog.get(view.key) || saved.get(view.key)).name;
    const heading = element('h2', '', label);
    heading.id = 'subscriptions-panel-title';
    const head = element('div', 'sheethead');
    head.append(stack.length > 1 ? tap('back', 'Назад', () => closePanel()) : element('span'),
      heading, tap('close', 'Закрыть', () => closePanel(true)));
    surface.classList.toggle('picker', picker);
    surface.replaceChildren(head);
    if (picker) surface.append(searchField(view));
    surface.append(list);
    panel.append(notice);
    renderPanelBody();
    if (!panel.open) panel.showModal();
    list.scrollTop = view.scroll;
    onNavigate();
  }

  function openPanel(type, options) {
    if (top()) top().scroll = list.scrollTop;
    stack.push({...searchState(), type, ...options});
    renderPanel();
  }

  function closePanel(all = false) {
    if (all) stack.length = 0;
    else stack.pop();
    renderPanel();
  }

  return {
    open() {
      if (!root.hidden) return;
      root.hidden = false;
      Object.assign(home, searchState());
      bar.querySelector('input').value = '';
      picked.clear();
      editing = false;
      feed.scrollTop = 0;
      title.focus({preventScroll: true});
      const loading = refresh();
      schedule = null;
      refreshPlan();
      return loading;
    },
    back,
    refreshAfterResume,
    openStats,
    get statsOpen() { return statsDialog.open; },
    setAdminVisible(visible) {
      adminButton.hidden = !visible;
    },
    get canGoBack() { return Boolean((data && (home.query || editing)) || panel.open); },
    get active() { return !root.hidden; }
  };
}
