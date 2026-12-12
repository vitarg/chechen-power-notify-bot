import './subscriptions.css';
import {formatDate, isDateKey, outageTime} from './dates.js';
import {buildZoneTree} from './zone-tree.js';
import {placeLabel, searchZones} from './zone-search.js';

const PAGE_SIZE = 60;
const STREET_HINT = 'По подписке на улицу бот сообщит об отключениях на ней и во всём её районе.';
const plurals = new Intl.PluralRules('ru');

function settlementCount(count) {
  const forms = {one: 'населённый пункт', few: 'населённых пункта', many: 'населённых пунктов'};
  return count + ' ' + forms[plurals.select(count)];
}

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
  return error.status === 401 ? 'Чтобы управлять подписками, откройте карту из чата с ботом в Telegram.' : fallback;
}

function iconButton(label, icon, action) {
  const control = button('', 'subscriptions-icon ' + icon, action);
  control.setAttribute('aria-label', label);
  control.title = label;
  return control;
}

export function installSubscriptions({
  root, load, getCached, onChange, subscribe, unsubscribe, setDistrictMode,
  loadOutageStats, loadSettings, updateSettings, onClose, onNavigate, onOpenAdmin,
}) {
  root.classList.add('subscriptions');
  const content = element('main', 'subscriptions-content');
  const bar = element('header', 'subscriptions-heading');
  const titleRow = element('div', 'subscriptions-title-row');
  const backButton = iconButton('Назад', 'subscriptions-back', back);
  const title = element('h1', '', 'Мои подписки');
  title.tabIndex = -1;
  const settingsButton = iconButton('Настройки уведомлений', 'subscriptions-settings', openSettings);
  settingsButton.hidden = !loadSettings;
  const mapButton = iconButton('Открыть карту', 'subscriptions-map', close);
  const adminButton = button('Админка', 'subscriptions-admin', () => onOpenAdmin?.());
  adminButton.hidden = true;
  titleRow.append(backButton, title, settingsButton, mapButton);

  const searchBar = element('div', 'subscriptions-search-bar');
  const search = element('input', 'subscriptions-search');
  search.type = 'search';
  search.placeholder = 'Город, село или улица';
  search.setAttribute('aria-label', 'Найти город, район, село или улицу');
  search.autocomplete = 'off';
  const reset = iconButton('Очистить поиск', 'subscriptions-clear', () => {
    clearSearch();
    title.focus({preventScroll: true});
  });
  searchBar.append(search, reset);
  bar.append(titleRow, searchBar);
  const lists = element('div', 'subscriptions-lists');
  const notice = element('div', 'subscriptions-notice');
  notice.setAttribute('role', 'status');
  content.append(bar, lists, notice);
  const dialog = element('dialog', 'subscriptions-card subscriptions-example');
  dialog.setAttribute('aria-labelledby', 'zone-example-heading');
  const settingsDialog = element('dialog', 'subscriptions-card subscriptions-stats-dialog');
  settingsDialog.setAttribute('aria-labelledby', 'zone-settings-heading');
  root.replaceChildren(content, dialog, settingsDialog);
  const statsDialog = element('dialog', 'subscriptions-card subscriptions-stats-dialog');
  statsDialog.setAttribute('aria-labelledby', 'zone-stats-heading');
  document.body.append(statsDialog);

  let data;
  let catalog = new Map();
  let tree = buildZoneTree([]);
  let generation = 0;
  let visibleLimit = PAGE_SIZE;
  let beforeSearch = {scroll: 0, limit: PAGE_SIZE};
  let noticeTimer;
  let removedLast = false;
  const path = [];
  const changes = new Map();
  let statsDays = '30';
  let statsKind = 'districts';
  let statsData = null;
  let statsLoading = false;
  let statsError = false;
  let settingsData = null;
  let settingsBusy = false;
  let settingsError = '';

  function navigate(node) {
    path.push({node, scroll: lists.scrollTop, limit: visibleLimit});
    search.value = '';
    visibleLimit = PAGE_SIZE;
    render();
    lists.scrollTop = 0;
    title.focus({preventScroll: true});
  }

  function browse() {
    search.value = '';
    path.length = 0;
    lists.scrollTop = 0;
    if (data.subscriptions.length || removedLast) navigate(null);
    else {
      render();
      title.focus({preventScroll: true});
    }
  }

  function clearSearch() {
    search.value = '';
    visibleLimit = beforeSearch.limit;
    render();
    lists.scrollTop = beforeSearch.scroll;
  }

  search.addEventListener('input', () => {
    if (!search.value) return clearSearch();
    if (reset.hidden) beforeSearch = {scroll: lists.scrollTop, limit: visibleLimit};
    visibleLimit = PAGE_SIZE;
    render();
    lists.scrollTop = 0;
  });

  function close() {
    generation++;
    root.hidden = true;
    hideNotice();
    onClose();
  }

  function back() {
    if (settingsDialog.open) return settingsDialog.close();
    if (statsDialog.open) return statsDialog.close();
    if (dialog.open) return dialog.close();
    if (root.hidden) return;
    if (search.value) return clearSearch();
    if (!path.length) return close();
    const previous = path.pop();
    visibleLimit = previous.limit;
    render();
    lists.scrollTop = previous.scroll;
    title.focus({preventScroll: true});
  }

  function hideNotice() {
    clearTimeout(noticeTimer);
    notice.replaceChildren();
  }

  function showNotice(message, undo, label = 'Вернуть') {
    hideNotice();
    notice.append(element('span', '', message));
    if (undo) notice.append(button(label, '', undo));
    noticeTimer = setTimeout(hideNotice, undo ? 8000 : 4500);
  }

  function showExample(zone) {
    const example = zone.example;
    const heading = element('h2', '', zone.name);
    heading.id = 'zone-example-heading';
    const date = isDateKey(example.date) ? formatDate(example.date, true) + ' ' + example.date.slice(0, 4) : '';
    const when = [date, outageTime(example.start, example.end, example.durationText)?.label].filter(Boolean).join(' · ');
    dialog.replaceChildren(element('p', 'subscriptions-muted', 'Пример из объявления'), heading);
    if (when) dialog.append(element('p', 'subscriptions-example-date', when));
    dialog.append(element('blockquote', '', example.text),
      button('Закрыть', 'subscriptions-primary', () => dialog.close()));
    dialog.showModal();
    onNavigate();
  }
  dialog.addEventListener('close', onNavigate);
  statsDialog.addEventListener('close', onNavigate);
  settingsDialog.addEventListener('close', onNavigate);

  const QUIET_PRESETS = [
    ['Выкл', null, null],
    ['22:00–08:00', 22, 8],
    ['23:00–07:00', 23, 7],
    ['21:00–09:00', 21, 9],
  ];

  function renderSettingsDialog() {
    const heading = element('h2', '', 'Настройки уведомлений');
    heading.id = 'zone-settings-heading';
    const body = element('div', 'subscriptions-stats-list');

    if (settingsBusy && !settingsData) {
      body.append(element('p', 'subscriptions-muted', 'Загружаем настройки…'));
    } else if (settingsError && !settingsData) {
      body.append(element('p', 'subscriptions-muted', settingsError));
    } else if (settingsData) {
      const remTitle = element('h3', 'subscriptions-section', 'Утреннее напоминание');
      const remHint = element('p', 'subscriptions-muted', 'Напоминание в 08:00 в день планового отключения.');
      const remRow = element('div', 'subscriptions-stats-chips');
      for (const [val, label] of [[true, 'Включено'], [false, 'Отключено']]) {
        const chip = button(label, 'subscriptions-filter' + (settingsData.remindersEnabled === val ? ' is-active' : ''), () => {
          if (settingsData.remindersEnabled === val || settingsBusy) return;
          saveSettings({remindersEnabled: val});
        });
        chip.disabled = settingsBusy;
        remRow.append(chip);
      }

      const quietTitle = element('h3', 'subscriptions-section', 'Тихие часы (МСК)');
      const quietHint = element(
        'p',
        'subscriptions-muted',
        'В эти часы напоминания и сообщения о будущих отключениях приходят без звука. Срочные уведомления на сегодня — как обычно.'
      );
      const quietRow = element('div', 'subscriptions-stats-chips');
      for (const [label, start, end] of QUIET_PRESETS) {
        const active = settingsData.quietHoursStart === start && settingsData.quietHoursEnd === end;
        const chip = button(label, 'subscriptions-filter' + (active ? ' is-active' : ''), () => {
          if (active || settingsBusy) return;
          saveSettings({quietHoursStart: start, quietHoursEnd: end});
        });
        chip.disabled = settingsBusy;
        quietRow.append(chip);
      }

      body.append(remTitle, remHint, remRow, quietTitle, quietHint, quietRow);
      if (settingsError) body.append(element('p', 'subscriptions-muted', settingsError));
    }

    body.append(adminButton);
    settingsDialog.replaceChildren(
      heading,
      body,
      button('Закрыть', 'subscriptions-primary', () => settingsDialog.close())
    );
  }

  async function saveSettings(patch) {
    if (!updateSettings || settingsBusy) return;
    settingsBusy = true;
    settingsError = '';
    renderSettingsDialog();
    try {
      const result = await updateSettings(patch);
      settingsData = result.settings;
    } catch (error) {
      settingsError = failure(error, 'Не удалось сохранить настройки.');
    } finally {
      settingsBusy = false;
      if (settingsDialog.open) renderSettingsDialog();
    }
  }

  async function openSettings() {
    if (!loadSettings) return;
    settingsError = '';
    if (!settingsDialog.open) settingsDialog.showModal();
    settingsBusy = true;
    renderSettingsDialog();
    onNavigate();
    try {
      const result = await loadSettings();
      settingsData = result.settings;
    } catch (error) {
      settingsError = failure(error, 'Не удалось загрузить настройки.');
    } finally {
      settingsBusy = false;
      if (settingsDialog.open) renderSettingsDialog();
    }
  }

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
      for (const step of path) {
        if (step.node) step.node = tree.cityDistrictsById.get(step.node.id) || tree.byId.get(step.node.id);
      }
    }
    data = snapshot;
    for (const [key, state] of changes) {
      if (!state.retry) continue;
      const saved = data.subscriptions.find(item => item.key === key);
      if (state.operation === 'remove' ? !saved : saved && (!state.districtMode || saved.districtMode === state.districtMode)) {
        changes.delete(key);
      }
    }
  }

  window.addEventListener('online', () => {
    if (Array.from(changes.values()).some(state => state.retry)) load().catch(() => {});
  });

  onChange(next => {
    if (!data) return;
    setData(next);
    if (!root.hidden) render();
    if (statsDialog.open) renderStatsDialog();
  });

  async function refresh() {
    const current = ++generation;
    data = null;
    path.length = 0;
    removedLast = false;
    visibleLimit = PAGE_SIZE;
    search.value = '';
    searchBar.hidden = backButton.hidden = true;
    title.textContent = 'Мои подписки';
    onNavigate();
    lists.replaceChildren(element('p', 'subscriptions-muted', 'Загружаем подписки…'));
    try {
      const result = await load();
      if (generation !== current) return;
      setData(result);
      searchBar.hidden = false;
      render();
    } catch (error) {
      if (generation !== current) return;
      lists.replaceChildren(
        element('p', 'subscriptions-muted', failure(error, 'Не удалось загрузить подписки.')),
        button('Загрузить снова', 'subscriptions-primary', refresh)
      );
    }
  }

  function redraw() {
    if (statsDialog.open) renderStatsDialog();
    if (!root.hidden && data) render();
  }

  async function change(zone, operation, districtMode) {
    const {key} = zone;
    if (changes.get(key)?.pending) return;
    const wasEmpty = !data.subscriptions.length;
    const state = {pending: 'Сохраняем…'};
    changes.set(key, state);
    const onCheck = () => {
      state.pending = 'Проверяем…';
      redraw();
    };
    redraw();
    try {
      let result;
      if (operation === 'remove') result = await unsubscribe(key, {onCheck});
      else if (operation === 'mode') result = await setDistrictMode(key, districtMode, {onCheck});
      else result = await subscribe(key, {districtMode, onCheck});
      changes.delete(key);
      if (root.hidden || !data) return;
      const name = placeLabel(zone).name;
      if (operation === 'remove') {
        removedLast = !data.subscriptions.length;
        const district = zone.kind === 'street' && tree.cityDistrictsById.get(zone.groupId)?.zone;
        const overlap = district && data.subscriptions.some(item => item.key === district.key);
        const message = 'Подписка отменена · ' + name + (overlap ? '. Подписка на район осталась.' : '');
        showNotice(message, () => {
          hideNotice();
          change(zone, 'restore', districtMode);
        });
      } else if (result.backfillPending) {
        showNotice('Изменения сохранены. Уже известные отключения не удалось отправить в чат.');
      } else if (operation === 'restore') {
        showNotice('Подписка восстановлена · ' + name);
      } else if (operation === 'add') {
        showNotice('Подписка оформлена · ' + name + (wasEmpty ? '. Если уже есть объявления, бот пришлёт их сразу.' : ''));
      }
    } catch (error) {
      if (error.status === 404 || error.status === 409) {
        changes.delete(key);
        if (!root.hidden) {
          await refresh();
          showNotice('Список мест изменился. Выберите место ещё раз.');
        }
        return;
      }
      const action = operation === 'remove' ? 'отписаться' : operation === 'mode' ? 'изменить настройку' : 'подписаться';
      const message = failure(error, navigator.onLine
        ? 'Не удалось ' + action + '. Попробуйте ещё раз.'
        : 'Нет связи. Проверим подписку, когда интернет появится.');
      const retry = () => change(zone, operation, districtMode);
      changes.set(key, {message, retry, operation, districtMode});
      if (operation === 'restore' && !root.hidden) showNotice(message, retry, 'Повторить');
    } finally {
      redraw();
    }
  }

  function card(zone, saved, home = false) {
    const row = element('article', 'subscriptions-card');
    const hasExample = Boolean(zone.example?.text?.trim());
    const header = hasExample
      ? button('', 'subscriptions-row', () => showExample(zone))
      : element('div', 'subscriptions-row');
    const {name, detail} = placeLabel(zone);
    header.append(element('strong', '', name));
    let subtitle = detail;
    if (zone.kind === 'street' && path.at(-1)?.node?.streets && !search.value) subtitle = '';
    if (detail === 'городской округ ' + name) subtitle = '';
    if (!saved && zone.kind === 'district') subtitle = 'Включая частичные отключения';
    if (name === 'Грозный' && zone.kind === 'settlement') subtitle = 'Когда в объявлении указан город';
    if (subtitle && subtitle !== name) header.append(element('span', 'subscriptions-muted', subtitle));
    if (hasExample) {
      header.setAttribute('aria-label', 'Пример объявления · ' + zone.name);
      header.setAttribute('aria-haspopup', 'dialog');
      if (subtitle) header.setAttribute('aria-description', subtitle);
    }
    const state = changes.get(zone.key);
    const caption = saved ? 'Отписаться' : 'Подписаться';
    const label = state?.pending || (state?.retry ? 'Повторить' : saved && !home ? '✓ Вы подписаны' : caption);
    const action = button(label, 'subscriptions-action', state?.retry || (() =>
      change(zone, saved ? 'remove' : 'add', saved?.districtMode)));
    action.classList.toggle('is-primary', !saved && !state);
    action.disabled = Boolean(state?.pending);
    action.setAttribute('aria-label', (state ? label : caption) + ' · ' + zone.name);
    action.dataset.zoneKey = zone.key;
    row.append(header, action);
    if (saved && (zone.kind === 'district' || saved.districtMode) && setDistrictMode) {
      const toggle = element('div', 'subscriptions-mode-toggle');
      toggle.setAttribute('role', 'group');
      toggle.setAttribute('aria-label', 'Какие отключения сообщать · ' + zone.name);
      for (const [mode, text] of [['all', 'Включая частичные'], ['full', 'Только весь район']]) {
        const selected = (saved.districtMode || 'all') === mode;
        const option = button(text, 'subscriptions-mode-btn', () => {
          if (!selected) change(zone, 'mode', mode);
        });
        option.setAttribute('aria-pressed', String(selected));
        option.disabled = Boolean(state?.pending);
        toggle.append(option);
      }
      row.append(toggle);
    }
    if (state?.message) {
      const warning = element('p', 'subscriptions-error', state.message);
      warning.setAttribute('role', 'alert');
      row.append(warning);
    }
    return row;
  }

  function group(label) {
    const section = element('section', 'subscriptions-group');
    if (label) section.append(element('h2', 'subscriptions-section', label));
    const rows = element('div', 'subscriptions-rows');
    section.append(rows);
    lists.append(section);
    return rows;
  }

  function folders(nodes, heading) {
    const rows = group(heading);
    for (const node of nodes) {
      const detail = node.id === 'грозный' ? 'Районы, улицы и пригороды'
        : node.streets ? 'Улицы · ' + node.streets.length
        : settlementCount(node.settlements.length + Number(node.primaryZone?.kind === 'settlement'));
      const control = button('', 'subscriptions-folder', () => navigate(node));
      control.append(element('strong', '', node.name), element('span', 'subscriptions-muted', detail));
      rows.append(control);
    }
  }

  function render() {
    if (!data) return;
    const focused = document.activeElement?.dataset.zoneKey;
    const query = search.value.trim();
    const node = path.at(-1)?.node;
    const saved = new Map(data.subscriptions.map(item => [item.key, item]));
    const home = !path.length && !query && (saved.size || removedLast);
    title.textContent = query ? 'Поиск' : node?.name || (path.length ? 'Выбор места' : 'Мои подписки');
    backButton.hidden = !path.length && !search.value;
    reset.hidden = !search.value;
    lists.replaceChildren();

    function places(items, label) {
      if (!items.length) return;
      const rows = group(label);
      for (const zone of items.slice(0, visibleLimit)) rows.append(card(zone, saved.get(zone.key), home));
      if (items.length > visibleLimit) {
        lists.append(button('Показать ещё', 'subscriptions-more', () => {
          visibleLimit += PAGE_SIZE;
          render();
        }));
      }
    }
    function browseButton() {
      lists.append(button('Выбрать из списка', 'subscriptions-browse', browse));
    }
    function hint(text) {
      lists.append(element('p', 'subscriptions-muted', text));
    }

    if (query) {
      const scoped = Boolean(node);
      const pool = node?.streets || (scoped
        ? [node.primaryZone, ...node.settlements, ...node.cityDistricts.flatMap(d => [d.zone, ...d.streets])].filter(Boolean)
        : data.zones);
      const {items, house} = searchZones(pool, query);
      if (items.length) {
        if (house) hint('Подписка действует на всю улицу. Отдельный дом выбрать нельзя.');
        places(items, 'Найдено · ' + items.length);
        if (items.some(item => item.kind === 'street')) hint(STREET_HINT);
      } else {
        const empty = element('div', 'subscriptions-empty');
        empty.setAttribute('role', 'status');
        empty.append(element('h2', '', 'Ничего не нашли'), element('p', 'subscriptions-muted',
          scoped ? 'В этом списке совпадений нет.' : 'Проверьте название или выберите место из списка либо на карте.'));
        lists.append(empty);
        if (scoped) lists.append(button('Искать по всей Чечне', 'subscriptions-primary', () => {
          path.length = 0;
          render();
        }));
        browseButton();
        lists.append(button('Открыть карту', 'subscriptions-primary', close));
      }
    } else if (home) {
      browseButton();
      places(data.subscriptions.map(item => catalog.get(item.key) || item));
      if (!saved.size) hint('У вас пока нет подписок.');
    } else if (node?.streets) {
      places([node.zone]);
      hint(STREET_HINT);
      places(node.streets, 'Улицы района');
    } else if (node) {
      if (node.primaryZone) places([node.primaryZone]);
      if (node.cityDistricts.length) folders(node.cityDistricts, 'Районы Грозного');
      places(node.settlements, node.id === 'грозный' ? 'Пригороды и посёлки' : 'Населённые пункты');
    } else {
      if (!saved.size) hint('Выберите место. Бот сообщит в Telegram о предстоящих отключениях.');
      if (tree.territories.length) {
        folders(tree.territories, 'Города и районы');
        places(tree.otherZones, 'Другие места из объявлений');
      } else if (data.zones.length) places(data.zones);
      else hint('Пока нет мест для выбора. Попробуйте позже.');
    }
    if (focused) {
      const next = Array.from(lists.querySelectorAll('[data-zone-key]')).find(n => n.dataset.zoneKey === focused);
      next?.focus({preventScroll: true});
    }
    onNavigate();
  }

  return {
    open() {
      if (!root.hidden) return;
      root.hidden = false;
      lists.scrollTop = 0;
      title.focus({preventScroll: true});
      return refresh();
    },
    back,
    openStats,
    get statsOpen() { return statsDialog.open; },
    setAdminVisible(visible) {
      adminButton.hidden = !visible;
    },
    get canGoBack() { return Boolean(search.value || path.length || dialog.open || settingsDialog.open); },
    get active() { return !root.hidden; }
  };
}
