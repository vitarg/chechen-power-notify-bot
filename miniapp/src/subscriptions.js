import './subscriptions.css';
import brandMark from './assets/brand-mark.svg';
import {formatDate, isDateKey, timeInterval} from './dates.js';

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

function fullDate(value) {
  return isDateKey(value) ? formatDate(value, true) + ' ' + value.slice(0, 4) : '';
}

function failure(error, fallback) {
  return error.status === 401 ? 'Чтобы управлять подписками, откройте карту из чата с ботом в Telegram.' : fallback;
}

export function installSubscriptions({root, load, subscribe, onClose, onNavigate}) {
  root.classList.add('subscriptions');
  const bar = element('header', 'subscriptions-bar');
  const backButton = button('Назад', '', back);
  bar.append(backButton, element('strong', '', 'Карта отключений'));
  const content = element('main', 'subscriptions-content');
  root.replaceChildren(bar, content);
  let page = 'home';
  let selected;
  let data;
  let message = '';
  let saving = false;
  let generation = 0;

  function back() {
    if (root.hidden || saving) return;
    if (page === 'home') {
      generation++;
      root.hidden = true;
      onClose();
      return;
    }
    navigate(page === 'detail' ? 'catalog' : 'home');
  }

  function navigate(next, notice = '') {
    message = notice;
    page = next;
    render();
    content.scrollTop = 0;
    content.querySelector('h1').focus({preventScroll: true});
    onNavigate();
  }

  async function refresh(notice = '') {
    const current = ++generation;
    data = null;
    message = '';
    render();
    try {
      const result = await load();
      if (generation !== current) return;
      data = result;
      message = notice;
    } catch (error) {
      if (generation !== current) return;
      message = [notice, failure(error, 'Не удалось загрузить список подписок и зон.')].filter(Boolean).join(' ');
    }
    render();
  }

  async function save() {
    if (saving) return;
    saving = true;
    message = '';
    render();
    let result;
    try {
      result = await subscribe(selected.key);
    } catch (error) {
      saving = false;
      if (error.status === 409 || error.status === 404) {
        navigate('catalog');
        await refresh('Список зон изменился. Выберите зону ещё раз.');
      } else {
        message = failure(error, 'Не удалось подтвердить подписку. Повторите попытку.');
        render();
      }
      return;
    }
    saving = false;
    navigate('home');
    await refresh(result.backfillPending ? 'Вы подписались на зону. Прошлые объявления не удалось отправить в чат.' : 'Вы подписались на зону.');
  }

  function primary(label, handler) {
    const footer = element('div', 'subscriptions-actions');
    const action = button(label, 'subscriptions-primary', handler);
    action.disabled = saving;
    footer.append(action);
    content.append(footer);
  }

  function home() {
    if (data.subscriptions.length) {
      content.append(element('h2', 'subscriptions-section', 'Зоны'));
      for (const {name} of data.subscriptions) {
        const card = element('article', 'subscriptions-card subscriptions-saved');
        card.append(element('h3', '', name), element('p', '', 'Уведомления в чате включены'));
        content.append(card);
      }
    } else {
      const card = element('section', 'subscriptions-card subscriptions-empty');
      const logo = element('img', 'subscriptions-mark');
      logo.src = brandMark;
      logo.alt = '';
      card.append(logo, element('h2', '', 'Подписок пока нет'),
        element('p', '', 'Выберите зону. Бот напишет в чат, когда Чеченэнерго упомянет её в объявлении об отключении.'));
      content.append(card);
    }
    primary('Выбрать зону', () => navigate('catalog'));
  }

  function catalog() {
    const subscribed = new Set(data.subscriptions.map(item => item.key));
    if (data.zones.length) {
      const canSubscribe = data.zones.some(zone => !subscribed.has(zone.key));
      content.append(element('p', 'subscriptions-lead', canSubscribe
        ? 'Выберите зону, на которую хотите подписаться.'
        : 'Вы подписаны на все зоны из списка.'));
    }
    content.append(element('h2', 'subscriptions-section', 'Зоны из объявлений'));
    if (!data.zones.length) {
      content.append(element('p', 'subscriptions-card', 'Пока нет зон для выбора. Проверьте список позже.'));
    }
    for (const zone of data.zones) {
      const row = button('', 'subscriptions-card subscriptions-row', () => {
        selected = zone;
        navigate('detail');
      });
      const enabled = subscribed.has(zone.key);
      row.disabled = enabled;
      const date = fullDate(zone.lastMentionedOn);
      row.append(element('strong', '', zone.name));
      if (enabled || date) {
        row.append(element('span', 'subscriptions-muted', enabled ? 'Уведомления включены' : 'Последнее упоминание · ' + date));
      }
      if (!enabled) {
        const arrow = element('span', 'icon subscriptions-chevron');
        arrow.setAttribute('aria-hidden', 'true');
        row.append(arrow);
      }
      content.append(row);
    }
  }

  function detail() {
    content.append(element('p', 'subscriptions-lead', 'Бот напишет в чат, когда Чеченэнерго упомянет эту зону в объявлении об отключении.'));
    const example = selected.example;
    if (typeof example?.text === 'string' && example.text.trim()) {
      const card = element('section', 'subscriptions-card subscriptions-example');
      const when = [fullDate(example.date), timeInterval(example.start, example.end)].filter(Boolean).join(' · ');
      card.append(element('h2', 'subscriptions-muted', 'Пример из объявления'));
      if (when) card.append(element('strong', '', when));
      card.append(element('p', '', '«' + example.text + '»'));
      content.append(card);
    }
    primary(saving ? 'Сохраняем…' : 'Подписаться на зону', save);
  }

  function render() {
    backButton.disabled = saving;
    const title = page === 'detail' ? selected.name : page === 'catalog' ? 'Выбрать зону' : 'Мои подписки';
    const heading = element('h1', '', title);
    heading.tabIndex = -1;
    content.replaceChildren(heading);
    if (message) {
      const note = element('p', 'subscriptions-notice', message);
      note.setAttribute('role', 'status');
      content.append(note);
    }
    if (!data) {
      if (message) primary('Загрузить снова', () => refresh());
      else {
        const status = element('p', 'subscriptions-lead', 'Загружаем подписки…');
        status.setAttribute('role', 'status');
        content.append(status);
      }
    } else if (page === 'home') home();
    else if (page === 'catalog') catalog();
    else detail();
  }

  return {
    open() {
      if (!root.hidden) return;
      root.hidden = false;
      data = null;
      navigate('home');
      return refresh();
    },
    back,
    get active() { return !root.hidden; }
  };
}
