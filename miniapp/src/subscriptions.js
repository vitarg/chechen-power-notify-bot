import './subscriptions.css';
import {formatDate, isDateKey, outageTime} from './dates.js';
import {buildZoneTree} from './zone-tree.js';

const SEARCH_WORD_PREFIX = /^(?:город|село|поселок|станица|хутор|улица|переулок)\s+/u;
const SEARCH_DOT_PREFIX = /^(?:г|гор|с|пос|п|ст|х|мкр)\.\s*/u;
const PAGE_SIZE = 60;
const FILTER_TABS = [
  ['tree', 'По районам'],
  ['all', 'Все'],
  ['district', 'Районы'],
  ['settlement', 'Нас. пункты'],
  ['street', 'Улицы Грозного'],
];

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

function searchText(value) {
  const folded = value.toLocaleLowerCase('ru').replaceAll('ё', 'е').replace(/[\s‐‑‒–—-]+/gu, ' ').trim();
  const stripped = folded.replace(SEARCH_WORD_PREFIX, '').replace(SEARCH_DOT_PREFIX, '').trim();
  return stripped || folded;
}

function zoneSearchTerms(zone) {
  const values = [zone.name, ...(Array.isArray(zone.aliases) ? zone.aliases : [])];
  return values.map(searchText).filter(Boolean);
}

function matchesKind(zone, activeKind) {
  if (activeKind === 'all' || activeKind === 'tree') return true;
  const kind = zone.kind || 'zone';
  if (activeKind === 'settlement') return kind === 'settlement' || kind === 'zone';
  return kind === activeKind;
}

export function installSubscriptions({
  root,
  load,
  subscribe,
  unsubscribe,
  setDistrictMode,
  loadOutageStats,
  loadSettings,
  updateSettings,
  onClose,
  onNavigate,
  onOpenAdmin,
}) {
  root.classList.add('subscriptions');
  const bar = element('header', 'subscriptions-heading');
  const titleRow = element('div', 'subscriptions-title-row');
  const actions = element('div', 'subscriptions-actions');
  const settingsButton = button('Настройки', 'subscriptions-stats-btn', openSettings);
  settingsButton.hidden = !loadSettings;
  const statsButton = button('Рейтинг', 'subscriptions-stats-btn', openStats);
  statsButton.hidden = !loadOutageStats;
  const adminButton = button('Админка', 'subscriptions-admin', () => onOpenAdmin?.());
  adminButton.hidden = true;
  const backButton = button('Открыть карту', '', back);
  actions.append(settingsButton, statsButton, adminButton);
  const content = element('main', 'subscriptions-content');
  const title = element('h1', '', 'Мои подписки');
  title.tabIndex = -1;
  titleRow.append(title, backButton);
  bar.append(titleRow, actions);
  const search = element('input', 'subscriptions-search');
  search.type = 'search';
  search.placeholder = 'Район, село или улица Грозного';
  search.setAttribute('aria-label', 'Найти зону по названию');
  const filters = element('div', 'subscriptions-filters');
  filters.setAttribute('role', 'tablist');
  filters.setAttribute('aria-label', 'Категории зон');
  const filterButtons = new Map();
  let activeKind = 'tree';
  let selectedTerritoryId = null;
  let selectedCityDistrictId = null;
  let visibleLimit = PAGE_SIZE;

  for (const [kind, label] of FILTER_TABS) {
    const tab = button(label, 'subscriptions-filter', () => {
      if (activeKind === kind && !selectedTerritoryId && !selectedCityDistrictId) return;
      activeKind = kind;
      selectedTerritoryId = null;
      selectedCityDistrictId = null;
      visibleLimit = PAGE_SIZE;
      render();
      onNavigate();
    });
    tab.setAttribute('role', 'tab');
    filters.append(tab);
    filterButtons.set(kind, tab);
  }

  search.addEventListener('input', () => {
    visibleLimit = PAGE_SIZE;
    render();
  });

  const lead = element('p', 'subscriptions-lead', 'Выберите район, населённый пункт или улицу Грозного для уведомлений в Telegram.');
  const note = element('p', 'subscriptions-notice');
  note.setAttribute('role', 'status');
  const lists = element('div', 'subscriptions-lists');
  content.append(bar, search, filters, lead, note, lists);
  const dialog = element('dialog', 'subscriptions-card subscriptions-example');
  dialog.setAttribute('aria-labelledby', 'zone-example-heading');
  const statsDialog = element('dialog', 'subscriptions-card subscriptions-stats-dialog');
  statsDialog.setAttribute('aria-labelledby', 'zone-stats-heading');
  const settingsDialog = element('dialog', 'subscriptions-card subscriptions-stats-dialog');
  settingsDialog.setAttribute('aria-labelledby', 'zone-settings-heading');
  root.replaceChildren(content, dialog, statsDialog, settingsDialog);
  let data;
  let tree = buildZoneTree([]);
  let savingKey;
  let generation = 0;
  let adding = false;
  let statsDays = '30';
  let statsKind = 'districts';
  let statsData = null;
  let statsLoading = false;
  let statsError = false;
  let settingsData = null;
  let settingsBusy = false;
  let settingsError = '';

  function resetTreePath() {
    selectedTerritoryId = null;
    selectedCityDistrictId = null;
    visibleLimit = PAGE_SIZE;
  }

  function defaultKind() {
    return tree.territories.length ? 'tree' : 'all';
  }

  function setAdding(value) {
    adding = value;
    search.value = '';
    activeKind = defaultKind();
    resetTreePath();
    note.textContent = '';
    render();
    onNavigate();
    content.scrollTop = 0;
    if (value && !search.hidden) search.focus();
    else (lists.querySelector('.subscriptions-add') || title).focus();
  }

  function openTerritory(id) {
    selectedTerritoryId = id;
    selectedCityDistrictId = null;
    search.value = '';
    visibleLimit = PAGE_SIZE;
    render();
    onNavigate();
    content.scrollTop = 0;
  }

  function openCityDistrict(id) {
    selectedTerritoryId = 'грозный';
    selectedCityDistrictId = id;
    search.value = '';
    visibleLimit = PAGE_SIZE;
    render();
    onNavigate();
    content.scrollTop = 0;
  }

  function back() {
    if (settingsDialog.open) return settingsDialog.close();
    if (statsDialog.open) return statsDialog.close();
    if (dialog.open) return dialog.close();
    if (root.hidden || savingKey) return;
    if (activeKind === 'tree' && selectedCityDistrictId) {
      openTerritory('грозный');
      return;
    }
    if (activeKind === 'tree' && selectedTerritoryId) {
      selectedTerritoryId = null;
      selectedCityDistrictId = null;
      search.value = '';
      visibleLimit = PAGE_SIZE;
      render();
      onNavigate();
      content.scrollTop = 0;
      return;
    }
    if (adding && data) return setAdding(false);
    generation++;
    root.hidden = true;
    onClose();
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
        'В тихие часы несрочные уведомления (на будущие дни, напоминания и backfill) приходят без звука. Отключения на сегодня доставляются как обычно.'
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
        const catalogMap = new Map((data?.zones || []).map(zone => [zone.key, zone]));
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

          const zone = catalogMap.get(item.key);
          if (zone) {
            if (savedKeys.has(zone.key)) {
              row.append(element('span', 'subscriptions-stat-badge', '✓ В ваших подписках'));
            } else {
              const addBtn = button(savingKey === zone.key ? 'Сохраняем…' : '+ Подписаться', 'subscriptions-stat-add', async () => {
                await change(zone, false, {stayInPlace: true});
                if (statsDialog.open) renderStatsDialog();
              });
              addBtn.disabled = Boolean(savingKey);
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

  function openStats() {
    if (!loadOutageStats) return;
    renderStatsDialog();
    if (!statsDialog.open) statsDialog.showModal();
    onNavigate();
    fetchStats();
  }

  async function refresh() {
    const current = ++generation;
    data = null;
    tree = buildZoneTree([]);
    adding = false;
    activeKind = 'tree';
    resetTreePath();
    search.value = '';
    search.hidden = filters.hidden = lead.hidden = true;
    backButton.textContent = 'Открыть карту';
    onNavigate();
    title.textContent = 'Мои подписки';
    backButton.disabled = false;
    note.textContent = 'Загружаем подписки…';
    lists.replaceChildren();
    try {
      const result = await load();
      if (generation !== current) return;
      data = result;
      tree = buildZoneTree(data.zones);
      activeKind = defaultKind();
      note.textContent = '';
      render();
    } catch (error) {
      if (generation !== current) return;
      note.textContent = failure(error, 'Не удалось загрузить список подписок и зон.');
      lists.append(button('Загрузить снова', 'subscriptions-primary', () => {
        title.focus();
        refresh();
      }));
    }
  }

  async function change(zone, active, {stayInPlace = false} = {}) {
    if (savingKey) return;
    savingKey = zone.key;
    note.textContent = '';
    render();
    try {
      if (active) {
        await unsubscribe(zone.key);
        data.subscriptions = data.subscriptions.filter(item => item.key !== zone.key);
      } else {
        const result = await subscribe(zone.key);
        if (!data.subscriptions.some(item => item.key === result.subscription.key)) {
          data.subscriptions = [...data.subscriptions, result.subscription];
        }
        if (!stayInPlace) {
          adding = false;
          activeKind = defaultKind();
          resetTreePath();
          onNavigate();
          search.value = '';
        }
        if (result.backfillPending) note.textContent = 'Подписка включена. Прошлые объявления не удалось отправить в чат.';
      }
    } catch (error) {
      savingKey = null;
      if (error.status === 409 || error.status === 404) {
        await refresh();
        if (!note.textContent) note.textContent = 'Список зон изменился.';
        return;
      }
      note.textContent = failure(error, 'Не удалось подтвердить изменение. Повторите попытку.');
    }
    savingKey = null;
    render();
    const next = Array.from(lists.querySelectorAll('[data-zone-key]')).find(n => n.dataset.zoneKey === zone.key);
    (next || title).focus({preventScroll: true});
  }

  async function changeDistrictMode(zone, nextMode) {
    if (savingKey || !setDistrictMode) return;
    savingKey = zone.key;
    note.textContent = '';
    render();
    try {
      const result = await setDistrictMode(zone.key, nextMode);
      data.subscriptions = data.subscriptions.map(item => item.key === zone.key ? result.subscription : item);
      if (result.backfillPending) {
        note.textContent = 'Режим обновлён. Прошлые объявления не удалось отправить в чат.';
      }
    } catch (error) {
      savingKey = null;
      if (error.status === 409 || error.status === 404) {
        await refresh();
        return;
      }
      note.textContent = failure(error, 'Не удалось изменить режим уведомлений. Повторите попытку.');
    }
    savingKey = null;
    render();
  }

  function cardDetail(zone, active, saved) {
    if (active) {
      const mode = saved?.districtMode || (zone.kind === 'district' ? 'all' : null);
      if (mode === 'full') return '✓ Только весь район';
      if (mode === 'all') return '✓ Все упоминания района';
      return '✓ Уведомления включены';
    }
    const parts = [];
    if (zone.subtitle) parts.push(zone.subtitle);
    if (isDateKey(zone.lastMentionedOn)) {
      parts.push((parts.length ? '' : 'Последнее упоминание · ') + formatDate(zone.lastMentionedOn, true));
    } else if (zone.kind === 'street') {
      parts.push('улица и весь район');
    } else if (!parts.length) {
      parts.push('По справочнику');
    }
    return parts.join(' · ');
  }

  function card(zone, active, saved = null, {stayInPlace = false, drillLabel = null, onDrill = null} = {}) {
    const row = element('article', 'subscriptions-card');
    const hasExample = !onDrill && typeof zone.example?.text === 'string' && Boolean(zone.example.text.trim());
    const header = onDrill
      ? button('', 'subscriptions-row subscriptions-drill-row', onDrill)
      : hasExample
        ? button('', 'subscriptions-row', () => showExample(zone))
        : element('div', 'subscriptions-row');
    header.append(element('strong', '', zone.name));
    if (onDrill) {
      header.disabled = Boolean(savingKey);
      header.setAttribute('aria-label', `${zone.name}: ${drillLabel}`);
    } else if (hasExample) {
      header.disabled = Boolean(savingKey);
      header.setAttribute('aria-label', 'Пример объявления: ' + zone.name);
      header.setAttribute('aria-haspopup', 'dialog');
    }
    const detail = onDrill && !active ? drillLabel : cardDetail(zone, active, saved);
    header.append(element('span', 'subscriptions-muted', detail));
    if (hasExample) header.setAttribute('aria-description', detail);
    const caption = active ? 'Отключить' : 'Подписаться';
    const action = button(savingKey === zone.key ? 'Сохраняем…' : caption,
      active ? 'subscriptions-secondary' : 'subscriptions-primary', () => change(zone, active, {stayInPlace}));
    action.setAttribute('aria-label', caption + ' · ' + zone.name);
    action.dataset.zoneKey = zone.key;
    action.disabled = Boolean(savingKey);
    row.append(header, action);

    const districtMode = active ? (saved?.districtMode || (zone.kind === 'district' ? 'all' : null)) : null;
    if (districtMode && setDistrictMode) {
      const toggle = element('div', 'subscriptions-mode-toggle');
      toggle.setAttribute('role', 'group');
      toggle.setAttribute('aria-label', 'Режим уведомлений · ' + zone.name);
      for (const [mode, label] of [['all', 'Все упоминания'], ['full', 'Только весь район']]) {
        const option = button(label, 'subscriptions-mode-btn' + (districtMode === mode ? ' is-active' : ''), () => {
          if (districtMode !== mode) changeDistrictMode(zone, mode);
        });
        option.setAttribute('aria-pressed', String(districtMode === mode));
        option.disabled = Boolean(savingKey);
        toggle.append(option);
      }
      row.append(toggle);
    }
    return row;
  }

  function folderCard(label, detail, onOpen) {
    const row = element('article', 'subscriptions-card subscriptions-folder');
    const btn = button('', 'subscriptions-row subscriptions-drill-row', onOpen);
    btn.disabled = Boolean(savingKey);
    btn.append(element('strong', '', label), element('span', 'subscriptions-muted', detail));
    row.append(btn);
    return row;
  }

  function breadcrumbBar(backLabel, currentLabel, onBackClick) {
    const nav = element('div', 'subscriptions-breadcrumb');
    const backBtn = button('← ' + backLabel, 'subscriptions-crumb-back', onBackClick);
    backBtn.disabled = Boolean(savingKey);
    nav.append(backBtn, element('span', 'subscriptions-crumb-current', currentLabel));
    return nav;
  }

  function appendPaginatedZones(items, savedByKey, {stayInPlace = false} = {}) {
    for (const zone of items.slice(0, visibleLimit)) {
      const saved = savedByKey.get(zone.key) ?? null;
      lists.append(card(zone, Boolean(saved), saved, {stayInPlace}));
    }
    const remaining = items.length - visibleLimit;
    if (remaining > 0) {
      const more = button(`Показать ещё (${Math.min(remaining, PAGE_SIZE)} из ${remaining})`,
        'subscriptions-secondary subscriptions-more', () => {
          visibleLimit += PAGE_SIZE;
          render();
        });
      more.disabled = Boolean(savingKey);
      lists.append(more);
    }
  }

  function renderPopularSection(catalogMap, savedByKey) {
    const raw = Array.isArray(data?.popular) ? data.popular : [];
    const items = raw
      .map(item => catalogMap.get(item?.key))
      .filter(zone => zone && !savedByKey.has(zone.key));
    if (!items.length) return;
    lists.append(element('h2', 'subscriptions-section', 'Часто выбирают'));
    const wrap = element('div', 'subscriptions-popular');
    for (const zone of items) {
      const chip = button(
        savingKey === zone.key ? 'Сохраняем…' : `+ ${zone.name}`,
        'subscriptions-popular-chip',
        () => change(zone, false)
      );
      chip.dataset.zoneKey = zone.key;
      chip.disabled = Boolean(savingKey);
      chip.setAttribute('aria-label', 'Подписаться · ' + zone.name);
      wrap.append(chip);
    }
    lists.append(wrap);
  }

  function renderTree(catalogMap, savedByKey, query) {
    if (selectedCityDistrictId) {
      const node = tree.cityDistrictsById.get(selectedCityDistrictId);
      if (!node) {
        selectedCityDistrictId = null;
        return renderTree(catalogMap, savedByKey, query);
      }
      search.placeholder = `Поиск в «${node.name}»`;
      lists.append(breadcrumbBar('Грозный', node.name, () => openTerritory('грозный')));
      if (query) {
        const localMatches = node.streets.filter(zone => zoneSearchTerms(zone).some(term => term.includes(query)));
        if (localMatches.length) {
          localMatches.sort((a, b) => {
            const aPrefix = zoneSearchTerms(a).some(term => term.startsWith(query));
            const bPrefix = zoneSearchTerms(b).some(term => term.startsWith(query));
            return Number(bPrefix) - Number(aPrefix);
          });
          lists.append(element('h2', 'subscriptions-section', `Улицы · найдено ${localMatches.length}`));
          appendPaginatedZones(localMatches, savedByKey, {stayInPlace: true});
          return;
        }
        renderEmptySearch(query, {
          hint: `В «${node.name}» ничего не найдено.`,
          globalFallback: true,
        });
        return;
      }
      if (node.zone) {
        const saved = savedByKey.get(node.zone.key) ?? null;
        lists.append(card(node.zone, Boolean(saved), saved, {stayInPlace: true}));
      }
      lists.append(element('h2', 'subscriptions-section', `Улицы района · ${node.streets.length}`));
      appendPaginatedZones(node.streets, savedByKey, {stayInPlace: true});
      return;
    }

    if (selectedTerritoryId) {
      const node = tree.byId.get(selectedTerritoryId);
      if (!node) {
        selectedTerritoryId = null;
        return renderTree(catalogMap, savedByKey, query);
      }
      search.placeholder = `Поиск в «${node.name}»`;
      lists.append(breadcrumbBar('Все территории', node.name, () => {
        selectedTerritoryId = null;
        search.value = '';
        visibleLimit = PAGE_SIZE;
        render();
        onNavigate();
      }));
      if (query) {
        const scopedPool = [
          ...(node.primaryZone ? [node.primaryZone] : []),
          ...node.cityDistricts.map(d => d.zone),
          ...node.settlements,
          ...node.cityDistricts.flatMap(d => d.streets),
        ];
        const localMatches = scopedPool.filter(zone => zoneSearchTerms(zone).some(term => term.includes(query)));
        if (localMatches.length) {
          localMatches.sort((a, b) => {
            const aPrefix = zoneSearchTerms(a).some(term => term.startsWith(query));
            const bPrefix = zoneSearchTerms(b).some(term => term.startsWith(query));
            return Number(bPrefix) - Number(aPrefix);
          });
          lists.append(element('h2', 'subscriptions-section', `Найдено в «${node.name}» · ${localMatches.length}`));
          appendPaginatedZones(localMatches, savedByKey, {stayInPlace: true});
          return;
        }
        renderEmptySearch(query, {
          hint: `В «${node.name}» ничего не найдено.`,
          globalFallback: true,
        });
        return;
      }
      if (node.primaryZone) {
        const saved = savedByKey.get(node.primaryZone.key) ?? null;
        lists.append(card(node.primaryZone, Boolean(saved), saved, {stayInPlace: true}));
      }
      if (node.cityDistricts.length) {
        lists.append(element('h2', 'subscriptions-section', 'Районы Грозного · нажмите, чтобы открыть улицы'));
        for (const district of node.cityDistricts) {
          const saved = savedByKey.get(district.zone.key) ?? null;
          lists.append(card(district.zone, Boolean(saved), saved, {
            stayInPlace: true,
            drillLabel: `Улицы: ${district.streets.length}`,
            onDrill: () => openCityDistrict(district.id),
          }));
        }
      }
      if (node.settlements.length) {
        const heading = node.id === 'грозный'
          ? `Пригороды и посёлки · ${node.settlements.length}`
          : `Населённые пункты · ${node.settlements.length}`;
        lists.append(element('h2', 'subscriptions-section', heading));
        appendPaginatedZones(node.settlements, savedByKey, {stayInPlace: true});
      }
      return;
    }

    search.placeholder = 'Район, село или улица Грозного';
    renderPopularSection(catalogMap, savedByKey);
    lists.append(element('h2', 'subscriptions-section', 'Города и районы Чечни'));
    for (const node of tree.territories) {
      lists.append(folderCard(node.name, node.detail, () => openTerritory(node.id)));
    }
    const extraZones = tree.otherZones.filter(zone => !savedByKey.has(zone.key));
    if (extraZones.length) {
      lists.append(element('h2', 'subscriptions-section', 'Ориентиры из объявлений'));
      for (const zone of extraZones) lists.append(card(zone, false, null));
    }
  }

  function renderEmptySearch(query, {hint = null, globalFallback = false} = {}) {
    const empty = element('div');
    empty.setAttribute('role', 'status');
    const queryLabel = search.value.trim();
    empty.append(
      element('h2', 'subscriptions-empty-title', queryLabel
        ? 'По запросу «' + queryLabel + '» ничего не найдено'
        : 'В этой категории пока нет доступных зон'),
      element('p', 'subscriptions-empty-hint', hint || (activeKind !== 'all'
        ? 'Попробуйте переключить фильтр на «Все» или уточнить название.'
        : 'Проверьте название района, населённого пункта или улицы Грозного.'))
    );
    lists.append(empty);
    if (globalFallback) {
      lists.append(button('Искать по всей Чечне', 'subscriptions-primary subscriptions-reset', () => {
        activeKind = 'all';
        resetTreePath();
        render();
        onNavigate();
      }));
    }
    lists.append(button('Сбросить поиск', 'subscriptions-secondary subscriptions-reset', () => {
      search.value = '';
      if (!globalFallback) activeKind = defaultKind();
      visibleLimit = PAGE_SIZE;
      render();
      search.focus();
    }));
  }

  function render() {
    if (!data) return;
    backButton.disabled = Boolean(savingKey);
    lists.replaceChildren();
    const catalog = new Map(data.zones.map(zone => [zone.key, zone]));
    const savedByKey = new Map(data.subscriptions.map(item => [item.key, item]));
    const home = data.subscriptions.length > 0 && !adding;
    title.textContent = home ? 'Мои зоны' : adding ? 'Добавить зону' : 'Поиск зон';
    backButton.textContent = (adding || selectedTerritoryId || selectedCityDistrictId) ? 'Назад' : 'Открыть карту';
    search.hidden = filters.hidden = lead.hidden = home;
    search.disabled = Boolean(savingKey);
    lists.classList.toggle('subscriptions-saved-list', home);
    if (home) {
      for (const saved of data.subscriptions) {
        lists.append(card(catalog.get(saved.key) ?? saved, true, saved));
      }
      const add = button('Добавить зону', 'subscriptions-primary subscriptions-add', () => setAdding(true));
      add.disabled = Boolean(savingKey);
      lists.append(add);
      return;
    }

    const hasCategories = data.zones.some(zone => zone.kind === 'district' || zone.kind === 'street');
    const hasTree = tree.territories.length > 0;
    if (activeKind === 'tree' && !hasTree) activeKind = 'all';
    filters.hidden = !hasCategories;
    for (const [kind, tab] of filterButtons.entries()) {
      tab.hidden = kind === 'tree' && !hasTree;
      const selected = activeKind === kind;
      tab.classList.toggle('is-active', selected);
      tab.setAttribute('aria-selected', String(selected));
      tab.disabled = Boolean(savingKey);
    }

    const query = searchText(search.value);
    if (activeKind === 'tree' && (!query || selectedTerritoryId || selectedCityDistrictId)) {
      renderTree(catalog, savedByKey, query);
      return;
    }

    search.placeholder = 'Район, село или улица Грозного';
    if (!query && activeKind === 'all') {
      renderPopularSection(catalog, savedByKey);
    }
    for (const saved of data.subscriptions) catalog.delete(saved.key);
    if (!catalog.size) {
      search.hidden = filters.hidden = true;
      lists.append(element('p', 'subscriptions-muted', data.zones.length
        ? 'Все доступные зоны уже добавлены.' : 'Пока нет зон для выбора. Проверьте список позже.'));
      return;
    }
    const available = [...catalog.values()];
    const matches = available.filter(zone => {
      if (!matchesKind(zone, activeKind)) return false;
      if (!query) return true;
      return zoneSearchTerms(zone).some(term => term.includes(query));
    });
    if (query) {
      matches.sort((a, b) => {
        const aPrefix = zoneSearchTerms(a).some(term => term.startsWith(query));
        const bPrefix = zoneSearchTerms(b).some(term => term.startsWith(query));
        return Number(bPrefix) - Number(aPrefix);
      });
    }
    if (matches.length) {
      const heading = query
        ? `Результаты поиска · ${matches.length}`
        : activeKind === 'district' ? 'Районы'
        : activeKind === 'settlement' ? 'Населённые пункты'
        : activeKind === 'street' ? 'Улицы Грозного'
        : 'Доступные зоны';
      lists.append(element('h2', 'subscriptions-section', heading));
      appendPaginatedZones(matches, new Map());
      return;
    }
    renderEmptySearch(query);
  }

  return {
    open() {
      if (!root.hidden) return;
      root.hidden = false;
      content.scrollTop = 0;
      title.focus({preventScroll: true});
      onNavigate();
      return refresh();
    },
    back,
    setAdminVisible(visible) {
      adminButton.hidden = !visible;
    },
    get canGoBack() { return Boolean(adding || dialog.open || statsDialog.open || settingsDialog.open || selectedTerritoryId || selectedCityDistrictId); },
    get active() { return !root.hidden; }
  };
}
