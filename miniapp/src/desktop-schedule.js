import {outageTime} from './dates.js';

const dayLabel = new Intl.DateTimeFormat('ru-RU', {
  weekday: 'long', day: 'numeric', month: 'long', timeZone: 'UTC'
});

export const desktopLayout = window.matchMedia('(min-width: 960px)');

function coverage(item) {
  const ids = item.districtIds || [];
  if (ids.length && ids.every(id => item.fullDistrictIds?.includes(id) || item.zoneId === id)) {
    return [ids.length === 1 ? 'Весь район' : 'Все указанные районы', 'full'];
  }
  if (ids.length && ids.every(id => item.partialDistrictIds?.includes(id))) return ['Часть района', 'partial'];
  return ['Охват не уточнён', 'unknown'];
}

function noticeText(item) {
  const [scope, kind] = coverage(item);
  const title = kind === 'full' ? item.title.replace(/^Весь\s+(?=.+район$)/u, '') : item.title;
  const parts = /^([^:]+район):\s*(.+)$/iu.exec(title);
  return {title, heading: parts?.[1] || title, detail: parts?.[2] || scope, scope, kind};
}

export function installDesktopSchedule(selectNotice) {
  const el = id => document.getElementById(id);
  const card = el('card');
  const earlier = el('earlier-notices');
  const later = el('later-notices');
  const days = document.querySelector('.day-switch');
  const subscriptions = el('subscriptions-open');
  const calendar = el('calendar-open');
  el('schedule-list').addEventListener('click', event => {
    const row = event.target.closest('.notice-row');
    if (!row) return;
    selectNotice(Number(row.dataset.index));
    el('notice-title').focus({preventScroll: true});
    card.scrollIntoView({block: 'nearest'});
  });

  function row(item, index) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'notice-row';
    button.dataset.index = index;
    const {heading, detail} = noticeText(item);
    const time = outageTime(item.startsAt, item.endsAt, item.durationText, ' — ');
    for (const [cls, value] of [['row-time', time?.label || 'Время не указано'],
      ['row-title', heading], ['row-detail', detail]]) {
      const span = document.createElement('span');
      span.className = cls;
      span.textContent = value;
      button.append(span);
    }
    return button;
  }

  return {
    placeControls() {
      if (desktopLayout.matches) {
        el('schedule-tools').append(days, calendar);
        document.querySelector('.header').append(subscriptions);
        later.before(card);
      } else if (card.parentElement === el('schedule-list')) {
        document.querySelector('.heading').append(calendar);
        document.querySelector('.map-tools').append(days, subscriptions);
        document.querySelector('.map-hud').append(card);
        earlier.replaceChildren();
        later.replaceChildren();
      }
    },
    setDate(date) {
      el('schedule-date').textContent = dayLabel.format(new Date(date + 'T00:00:00Z'));
    },
    render(items, index) {
      if (!desktopLayout.matches) return;
      el('schedule-count').textContent = items.length;
      earlier.replaceChildren(...items.slice(0, index).map(row));
      later.replaceChildren(...items.slice(index + 1).map((item, i) => row(item, index + 1 + i)));
      const item = items[index];
      if (!item) return;
      const {title, scope, kind} = noticeText(item);
      if (el('notice-villages').hidden && el('notice-original').hidden) el('notice-title').textContent = title;
      const time = outageTime(item.startsAt, item.endsAt, item.durationText, ' — ');
      el('interval').textContent = time?.interval || 'Время не указано';
      el('notice-duration').textContent = time?.duration || '';
      el('notice-coverage').textContent = scope;
      el('notice-coverage').dataset.kind = kind;
    }
  };
}
