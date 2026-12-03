import './subscriptions.css';
import {formatDate, isDateKey, outageTime} from './dates.js';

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

const SEARCH_WORD_PREFIX = /^(?:город|село|поселок|станица|хутор|улица|переулок)\s+/u;
const SEARCH_DOT_PREFIX = /^(?:г|гор|с|пос|п|ст|х|мкр)\.\s*/u;

function searchText(value) {
  const folded = value.toLocaleLowerCase('ru').replaceAll('ё', 'е').replace(/[\s‐‑‒–—-]+/gu, ' ').trim();
  const stripped = folded.replace(SEARCH_WORD_PREFIX, '').replace(SEARCH_DOT_PREFIX, '').trim();
  return stripped || folded;
}

export function installSubscriptions({root, load, subscribe, unsubscribe, onClose, onNavigate, onOpenAdmin}) {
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
  search.placeholder = 'Например, Алхан-Чурт';
  search.setAttribute('aria-label', 'Найти зону по названию');
  search.addEventListener('input', render);
  const lead = element('p', 'subscriptions-lead', 'Выберите место, чтобы получать в Telegram объявления об отключениях.');
  const note = element('p', 'subscriptions-notice');
  note.setAttribute('role', 'status');
  const lists = element('div', 'subscriptions-lists');
  content.append(bar, search, lead, note, lists);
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
    search.value = '';
    search.hidden = lead.hidden = true;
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

  function card(zone, active) {
    const row = element('article', 'subscriptions-card');
    const hasExample = typeof zone.example?.text === 'string' && Boolean(zone.example.text.trim());
    const header = hasExample ? button('', 'subscriptions-row', () => showExample(zone)) : element('div', 'subscriptions-row');
    header.append(element('strong', '', zone.name));
    if (hasExample) {
      header.disabled = Boolean(savingKey);
      header.setAttribute('aria-label', 'Пример объявления: ' + zone.name);
      header.setAttribute('aria-haspopup', 'dialog');
    }
    let detail = hasExample ? 'Пример объявления' : 'Пример пока недоступен';
    if (active) detail = '✓ Уведомления включены';
    else if (isDateKey(zone.lastMentionedOn)) detail = 'Последнее упоминание · ' + formatDate(zone.lastMentionedOn, true);
    header.append(element('span', 'subscriptions-muted', detail));
    if (hasExample) header.setAttribute('aria-description', detail);
    const caption = active ? 'Отключить' : 'Подписаться';
    const action = button(savingKey === zone.key ? 'Сохраняем…' : caption,
      active ? 'subscriptions-secondary' : 'subscriptions-primary', () => change(zone, active));
    action.setAttribute('aria-label', caption + ' · ' + zone.name);
    action.dataset.zoneKey = zone.key;
    action.disabled = Boolean(savingKey);
    row.append(header, action);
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
    search.hidden = lead.hidden = home;
    search.disabled = Boolean(savingKey);
    lists.classList.toggle('subscriptions-saved-list', home);
    if (home) {
      for (const saved of data.subscriptions) {
        lists.append(card(catalog.get(saved.key) ?? saved, true));
      }
      const add = button('Добавить зону', 'subscriptions-primary subscriptions-add', () => setAdding(true));
      add.disabled = Boolean(savingKey);
      lists.append(add);
      return;
    }
    for (const saved of data.subscriptions) catalog.delete(saved.key);
    if (!catalog.size) {
      search.hidden = true;
      lists.append(element('p', 'subscriptions-muted', data.zones.length
        ? 'Все доступные зоны уже добавлены.' : 'Пока нет зон для выбора. Проверьте список позже.'));
      return;
    }
    const query = searchText(search.value);
    const matches = [...catalog.values()].filter(zone => searchText(zone.name).includes(query));
    if (query) {
      matches.sort((a, b) => Number(searchText(b.name).startsWith(query)) - Number(searchText(a.name).startsWith(query)));
    }
    if (matches.length) {
      lists.append(element('h2', 'subscriptions-section', query ? 'Результаты поиска' : 'Доступные зоны'));
      for (const zone of matches) lists.append(card(zone, false));
      return;
    }
    const empty = element('div');
    empty.setAttribute('role', 'status');
    empty.append(element('h2', 'subscriptions-empty-title', 'По запросу «' + search.value.trim() + '» ничего не найдено'),
      element('p', 'subscriptions-empty-hint', 'Проверьте название. В списке пока только места, которые встречались в объявлениях Чеченэнерго.'));
    lists.append(empty, button('Сбросить поиск', 'subscriptions-secondary subscriptions-reset', () => {
      search.value = '';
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
