import './subscriptions.css';
import {formatDate, isDateKey, outageTime} from './dates.js';

const SEARCH_WORD_PREFIX = /^(?:город|село|поселок|станица|хутор|улица|переулок)\s+/u;
const SEARCH_DOT_PREFIX = /^(?:г|гор|с|пос|п|ст|х|мкр)\.\s*/u;
const PAGE_SIZE = 60;
const FILTER_TABS = [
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
  if (activeKind === 'all') return true;
  const kind = zone.kind || 'zone';
  if (activeKind === 'settlement') return kind === 'settlement' || kind === 'zone';
  return kind === activeKind;
}

export function installSubscriptions({root, load, subscribe, unsubscribe, setDistrictMode, onClose, onNavigate, onOpenAdmin}) {
  root.classList.add('subscriptions');
  const bar = element('header', 'subscriptions-heading');
  const actions = element('div', 'subscriptions-actions');
  const adminButton = button('Админка', 'subscriptions-admin', () => onOpenAdmin?.());
  adminButton.hidden = true;
  const backButton = button('Открыть карту', '', back);
  actions.append(adminButton, backButton);
  const content = element('main', 'subscriptions-content');
  const title = element('h1', '', 'Мои подписки');
  title.tabIndex = -1;
  bar.append(title, actions);
  const search = element('input', 'subscriptions-search');
  search.type = 'search';
  search.placeholder = 'Район, село или улица Грозного';
  search.setAttribute('aria-label', 'Найти зону по названию');
  const filters = element('div', 'subscriptions-filters');
  filters.setAttribute('role', 'tablist');
  filters.setAttribute('aria-label', 'Категории зон');
  const filterButtons = new Map();
  let activeKind = 'all';
  let visibleLimit = PAGE_SIZE;

  for (const [kind, label] of FILTER_TABS) {
    const tab = button(label, 'subscriptions-filter', () => {
      if (activeKind === kind) return;
      activeKind = kind;
      visibleLimit = PAGE_SIZE;
      render();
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
  root.replaceChildren(content, dialog);
  let data;
  let savingKey;
  let generation = 0;
  let adding = false;

  function setAdding(value) {
    adding = value;
    search.value = '';
    activeKind = 'all';
    visibleLimit = PAGE_SIZE;
    note.textContent = '';
    render();
    onNavigate();
    content.scrollTop = 0;
    if (value && !search.hidden) search.focus();
    else (lists.querySelector('.subscriptions-add') || title).focus();
  }

  function back() {
    if (dialog.open) return dialog.close();
    if (root.hidden || savingKey) return;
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

  async function refresh() {
    const current = ++generation;
    data = null;
    adding = false;
    activeKind = 'all';
    visibleLimit = PAGE_SIZE;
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

  async function change(zone, active) {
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
        data.subscriptions = [...data.subscriptions, result.subscription];
        adding = false;
        activeKind = 'all';
        visibleLimit = PAGE_SIZE;
        onNavigate();
        search.value = '';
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

  function card(zone, active, saved = null) {
    const row = element('article', 'subscriptions-card');
    const hasExample = typeof zone.example?.text === 'string' && Boolean(zone.example.text.trim());
    const header = hasExample ? button('', 'subscriptions-row', () => showExample(zone)) : element('div', 'subscriptions-row');
    header.append(element('strong', '', zone.name));
    if (hasExample) {
      header.disabled = Boolean(savingKey);
      header.setAttribute('aria-label', 'Пример объявления: ' + zone.name);
      header.setAttribute('aria-haspopup', 'dialog');
    }
    const detail = cardDetail(zone, active, saved);
    header.append(element('span', 'subscriptions-muted', detail));
    if (hasExample) header.setAttribute('aria-description', detail);
    const caption = active ? 'Отключить' : 'Подписаться';
    const action = button(savingKey === zone.key ? 'Сохраняем…' : caption,
      active ? 'subscriptions-secondary' : 'subscriptions-primary', () => change(zone, active));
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

  function render() {
    if (!data) return;
    backButton.disabled = Boolean(savingKey);
    lists.replaceChildren();
    const catalog = new Map(data.zones.map(zone => [zone.key, zone]));
    const home = data.subscriptions.length > 0 && !adding;
    title.textContent = home ? 'Мои зоны' : adding ? 'Добавить зону' : 'Поиск зон';
    backButton.textContent = adding ? 'Назад' : 'Открыть карту';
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
    for (const saved of data.subscriptions) catalog.delete(saved.key);
    if (!catalog.size) {
      search.hidden = filters.hidden = true;
      lists.append(element('p', 'subscriptions-muted', data.zones.length
        ? 'Все доступные зоны уже добавлены.' : 'Пока нет зон для выбора. Проверьте список позже.'));
      return;
    }
    const available = [...catalog.values()];
    const hasCategories = available.some(zone => zone.kind === 'district' || zone.kind === 'street');
    filters.hidden = !hasCategories;
    for (const [kind, tab] of filterButtons.entries()) {
      const selected = activeKind === kind;
      tab.classList.toggle('is-active', selected);
      tab.setAttribute('aria-selected', String(selected));
      tab.disabled = Boolean(savingKey);
    }

    const query = searchText(search.value);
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
      for (const zone of matches.slice(0, visibleLimit)) lists.append(card(zone, false));
      const remaining = matches.length - visibleLimit;
      if (remaining > 0) {
        const more = button(`Показать ещё (${Math.min(remaining, PAGE_SIZE)} из ${remaining})`,
          'subscriptions-secondary subscriptions-more', () => {
            visibleLimit += PAGE_SIZE;
            render();
          });
        more.disabled = Boolean(savingKey);
        lists.append(more);
      }
      return;
    }
    const empty = element('div');
    empty.setAttribute('role', 'status');
    const queryLabel = search.value.trim();
    empty.append(
      element('h2', 'subscriptions-empty-title', queryLabel
        ? 'По запросу «' + queryLabel + '» ничего не найдено'
        : 'В этой категории пока нет доступных зон'),
      element('p', 'subscriptions-empty-hint', activeKind !== 'all'
        ? 'Попробуйте переключить фильтр на «Все» или уточнить название.'
        : 'Проверьте название района, населённого пункта или улицы Грозного.')
    );
    lists.append(empty, button('Сбросить поиск', 'subscriptions-secondary subscriptions-reset', () => {
      search.value = '';
      activeKind = 'all';
      visibleLimit = PAGE_SIZE;
      render();
      search.focus();
    }));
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
    get canGoBack() { return adding || dialog.open; },
    get active() { return !root.hidden; }
  };
}
