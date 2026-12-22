import './style.css';
import './desktop.css';
import {desktopLayout, installDesktopSchedule, noticeText} from './desktop-schedule.js';
import {installCalendar} from './calendar.js';
import {addDays, formatCheckTime, formatDate, isDateKey, outageTime, todayInGrozny} from './dates.js';
import {noticeShare, shareNotice} from './share.js';
import {mapStreets, noticeSelection} from './map-notices.js';
import {loadSchedule, SCHEDULE_NOTE} from './schedule.js';
import {renderStreetList} from './notice-streets.js';
import {installBotPromo} from './bot-promo.js';
import {connectTelegram, isTelegramLaunch} from './telegram.js';
import {installSubscriptions} from './subscriptions.js';
import {createZoneApi} from './zone-api.js';
import {installNoticeSubscriptions} from './notice-subscriptions.js';

const el = id => document.getElementById(id);

const query = new URLSearchParams(location.search);
const demo = query.get('demo') === '1';
const tunerEnabled = query.get('tuner') === '1';
const themePreview = demo && ['dark', 'light'].includes(query.get('theme')) ? query.get('theme') : null;
const colorScheme = window.matchMedia('(prefers-color-scheme: dark)');
let today = todayInGrozny();
let date = today;
let lastDay = addDays(today, 30);
let request;
let refreshAt = 0;
let loadedDate;
let notices = [];
let index = 0;
let selectedId;
let sharedNotice;
let map;
let mapStarted = false;
let selectedAreaCount = 0;
let camera = {canZoomIn: false, canZoomOut: false, focused: false};
let theme;
let manualTheme = null;
let dotTuner = null;
let telegram;
let sheetCollapsed = true;
let mapInfoOpen = false;
let sidebarCollapsed = false;
let hasRetryError = false;

const launchData = new URLSearchParams(location.hash.slice(1)).get('tgWebAppData') || '';
const initData = () => telegram?.initData || launchData;
const zoneApi = createZoneApi({demo, initData});
const desktopSchedule = installDesktopSchedule(selectNotice);
desktopSchedule.placeControls();
const noticeSubscriptions = installNoticeSubscriptions(el('notice-subscriptions'), zoneApi,
  () => demo || Boolean(initData()), saving => { el('subscriptions-open').disabled = saving; });
const subscriptions = installSubscriptions({
  root: el('subscriptions'),
  demo,
  ...zoneApi,
  onClose() {
    el('map-screen').hidden = false;
    syncSurface();
    noticeSubscriptions.show(notices[index], true);
    el('subscriptions-open').focus();
    measureMap();
    startMap();
    updateBackButton();
  },
  onNavigate: updateBackButton,
  onOpenAdmin: openAdmin
});
function openSubscriptions() {
  setMapInfoOpen(false);
  map?.closePlacePopup();
  el('map-screen').hidden = true;
  subscriptions.open();
  syncSurface();
}
function openAdmin() {
  const raw = initData();
  if (raw) {
    try { sessionStorage.setItem('cpn_tma_init_data', raw); } catch {}
  }
  location.assign('/admin/' + (location.hash || ''));
}
let adminCheckStarted = false;
async function checkAdminAccess() {
  if (demo || adminCheckStarted) return;
  const raw = initData();
  if (!raw) return;
  adminCheckStarted = true;
  try {
    const res = await fetch('/admin/api/me', {
      headers: {Authorization: 'tma ' + raw},
      cache: 'no-store'
    });
    if (res.ok) {
      el('admin-open').hidden = false;
      subscriptions.setAdminVisible(true);
      measureMap();
    }
  } catch {}
}
el('subscriptions-open').addEventListener('click', openSubscriptions);
el('outage-stats-open').addEventListener('click', () => {
  setMapInfoOpen(false);
  el('map-info-open').focus();
  subscriptions.openStats();
});
el('admin-open').addEventListener('click', openAdmin);

el('context').textContent = demo ? 'Чечня · демоданные' : 'Чечня · Чеченэнерго';
if (demo) el('schedule-source').textContent = 'Демонстрационное расписание · UTC+3';
const calendar = installCalendar({
  range: () => ({first: today, last: lastDay}),
  selected: () => date,
  select: chooseDate,
  onToggle: updateBackButton
});

function setSheetCollapsed(next) {
  sheetCollapsed = Boolean(next);
  const card = el('card');
  if (sheetCollapsed && el('sheet-body').contains(document.activeElement)) {
    el('sheet-toggle').focus({preventScroll: true});
  }
  card.dataset.collapsed = String(sheetCollapsed);
  el('sheet-toggle').setAttribute('aria-expanded', String(!sheetCollapsed));
  if (!sheetCollapsed) el('sheet-body').scrollTop = 0;
  measureMap();
  updateBackButton();
}

function setMapInfoOpen(next) {
  mapInfoOpen = Boolean(next);
  el('map-info-popover').hidden = !mapInfoOpen;
  el('map-info-open').setAttribute('aria-expanded', String(mapInfoOpen));
  updateBackButton();
}

function setSidebarCollapsed(next) {
  sidebarCollapsed = Boolean(next);
  el('map-screen').dataset.sidebarCollapsed = String(sidebarCollapsed);
  el('sidebar-expand').hidden = !sidebarCollapsed;
  measureMap();
}

function applyTheme() {
  theme = manualTheme || themePreview || telegram?.colorScheme || (desktopLayout.matches || colorScheme.matches ? 'dark' : 'light');
  document.documentElement.dataset.theme = theme;
  syncSurface();
  map?.setTheme(theme);
  dotTuner?.syncTheme();
}

function syncSurface() {
  const surface = subscriptions.active
    ? getComputedStyle(el('subscriptions')).getPropertyValue('--bg').trim()
    : theme === 'dark' ? '#23272c' : '#fffdf8';
  document.querySelector('meta[name="theme-color"]').content = surface;
  if (telegram?.isVersionAtLeast('6.9')) {
    telegram.setHeaderColor(surface);
    telegram.setBackgroundColor(surface);
  }
}

function updateBackButton() {
  if (!telegram?.isVersionAtLeast('6.1')) return;
  if (!subscriptions.active || subscriptions.canGoBack) telegram.BackButton.show();
  else telegram.BackButton.hide();
}

function updateCamera(nextCamera) {
  camera = nextCamera;
  el('zoom-in').disabled = !camera.canZoomIn;
  el('zoom-out').disabled = !camera.canZoomOut;
  updateFocusButton();
  updateBackButton();
}

function updateFocusButton() {
  const button = el('focus-zone');
  button.hidden = !selectedAreaCount;
  if (camera.focused) button.textContent = camera.regionalFocus ? 'Вся Чечня' : 'Весь город';
  else if (map?.selectedStreetCount) button.textContent = 'Показать улицы';
  else if (map?.selectedPlaceCount) button.textContent = 'К местам';
  else if (desktopLayout.matches) button.textContent = selectedAreaCount > 1 ? 'Показать районы' : 'Показать район';
  else button.textContent = selectedAreaCount > 1 ? 'К районам' : 'К району';
}

function syncMap(resetView = false) {
  const item = notices[index];
  const current = selectedId === undefined ? undefined : item;
  const streets = mapStreets(notices, current);
  selectedAreaCount = map?.setNotices(notices, current, streets, resetView) ?? 0;
  el('street-legend').hidden = !map || !streets.some(feature => !feature.properties.estimated);
  el('estimated-street-legend').hidden = !map || !streets.some(feature => feature.properties.estimated);
  if (item) renderStreetList(el('notice-streets'), item, map && focusStreet);
  updateFocusButton();
}

function showOverview() {
  selectedId = undefined;
  syncMap(true);
}

function focusStreet(feature) {
  if (selectedId === undefined) {
    selectedId = notices[index].id;
    syncMap();
  }
  if (!desktopLayout.matches) {
    setSheetCollapsed(true);
    el('sheet-toggle').focus({preventScroll: true});
  }
  map.focusNotice('streets', feature);
}

function districtScope(item) {
  const count = item.districtIds?.length ?? 0;
  if (!count) return '';
  const full = item.fullDistrictIds?.length ?? 0;
  if (full === count) return count === 1 ? 'Отключение объявлено во всём районе.' : 'Отключение объявлено во всех указанных районах.';
  if (item.partialDistrictIds?.length === count) return 'Отключение частичное. Проверьте свой адрес в объявлении.';
  return 'Проверьте в объявлении, входит ли ваш адрес в зону отключения.';
}

function setCardMessage(title, detail = '', retry = false, compactTitle = title) {
  hasRetryError = retry;
  desktopSchedule.render([], 0);
  noticeSubscriptions.show(null);
  el('notice').hidden = true;
  el('pager').hidden = true;
  el('message').hidden = false;
  el('message-title').textContent = title;
  el('message-detail').textContent = detail;
  el('message-detail').hidden = !detail;
  el('retry').hidden = !retry;
  el('calendar-source').hidden = !retry;
  el('peek-time').textContent = compactTitle;
  el('peek-count').hidden = true;
  el('peek-pager').hidden = true;
  el('announcement').textContent = [title, detail].filter(Boolean).join('. ');
  if (retry) setSheetCollapsed(false);
}

function renderNotice(refreshSubscriptions = false) {
  hasRetryError = false;
  const item = notices[index];
  el('message').hidden = true;
  el('notice').hidden = false;
  const villages = el('notice-villages');
  if (villages.dataset.noticeId !== item.id) villages.open = false;
  villages.dataset.noticeId = item.id;
  // Split only a plain enumeration of villages; preserve addresses and coverage exceptions verbatim.
  const parts = item.title.split(':');
  const names = parts.length === 2 && /район(?:ы)?$/iu.test(parts[0].trim())
    ? parts[1].split(',').map(part => /^с\.\s*([\p{Lu}][\p{L}\d -]*)$/u.exec(part.trim())?.[1])
    : [];
  const hasList = names.length >= 3 && names.every(Boolean);
  const meta = noticeText(item);
  const original = el('notice-original');
  const shortStreetTitle = item.streets?.length && item.title.length > 200 && parts.length > 1 &&
    parts[0].trim().length > 0 && parts[0].length < 100;
  const displayTitle = hasList || shortStreetTitle ? parts[0].trim() : meta.title;
  if (original.dataset.noticeId !== item.id) original.open = false;
  original.dataset.noticeId = item.id;
  original.hidden = !shortStreetTitle;
  original.querySelector('p').textContent = shortStreetTitle ? item.title : '';
  el('notice-title').textContent = displayTitle;
  villages.hidden = !hasList;
  if (hasList) {
    el('villages-summary').textContent = 'Список сёл (' + names.length + ')';
    el('villages-list').replaceChildren(...names.map(name => {
      const li = document.createElement('li');
      li.textContent = name;
      return li;
    }));
  }
  noticeSubscriptions.show(item, refreshSubscriptions);
  const time = outageTime(item.startsAt, item.endsAt, item.durationText, desktopLayout.matches ? ' — ' : '–');
  const intervalLabel = time?.label || 'Время не указано';
  el('interval').textContent = item.endDate
    ? formatDate(item.startDate) + ' ' + item.startsAt + ' – ' + formatDate(item.endDate) + ' ' + item.endsAt
    : time?.interval || intervalLabel;
  el('notice-duration').textContent = time?.duration || '';
  el('notice-duration').hidden = !time?.duration;

  const coverageEl = el('notice-coverage');
  coverageEl.textContent = meta.scope;
  coverageEl.dataset.kind = meta.kind;
  coverageEl.hidden = false;

  const scope = [districtScope(item), item.restrictions && !displayTitle.includes(item.restrictions)
    ? item.restrictions : ''].filter(Boolean).join(' · ');
  const scopeNote = el('district-scope');
  scopeNote.textContent = scope;
  scopeNote.hidden = !scope;
  if (hasList) villages.append(scopeNote);
  else villages.after(scopeNote);

  const source = el('source');
  source.hidden = !/^https?:\/\//i.test(item.sourceUrl || '');
  if (source.hidden) source.removeAttribute('href');
  else source.href = item.sourceUrl;

  const multiple = notices.length >= 2;
  el('pager').hidden = !multiple;
  el('notice-count').textContent = (index + 1) + ' из ' + notices.length;
  el('previous-notice').disabled = index === 0;
  el('next-notice').disabled = index === notices.length - 1;

  el('peek-time').textContent = el('interval').textContent;
  el('peek-count').textContent = (index + 1) + '/' + notices.length;
  el('peek-count').hidden = !multiple;
  el('peek-pager').hidden = !multiple;
  el('peek-previous').disabled = index === 0;
  el('peek-next').disabled = index === notices.length - 1;

  el('announcement').textContent = item.title + ', ' + intervalLabel;
  desktopSchedule.render(notices, index);
  syncMap();
}

function setDateLabels() {
  desktopSchedule.setDate(date);
  el('short-date').textContent = formatDate(date);
  el('calendar-open').setAttribute('aria-label', 'Выбрать дату, сейчас ' + formatDate(date, true));
  el('today').setAttribute('aria-pressed', String(date === today));
  const tomorrow = addDays(today, 1);
  el('tomorrow').setAttribute('aria-pressed', String(date === tomorrow));
  el('tomorrow').disabled = tomorrow > lastDay;
}

async function refreshSchedule() {
  request?.abort();
  const current = new AbortController();
  request = current;
  const timeout = setTimeout(() => current.abort(), 15000);
  const sameDate = date === loadedDate;
  setDateLabels();
  el('card').setAttribute('aria-busy', 'true');
  if (!sameDate) {
    loadedDate = undefined;
    notices = [];
    index = 0;
    showOverview();
    setCardMessage('Загружаем объявления…');
  }
  try {
    const data = await loadSchedule(date, {today, demo, signal: current.signal});
    if (request !== current) return;
    if (data.availableThrough) lastDay = data.availableThrough;
    setDateLabels();
    loadedDate = date;
    notices = data.outages;
    const shared = sharedNotice && notices.find(item => item.id.endsWith(sharedNotice));
    sharedNotice = undefined;
    if (shared) selectedId = shared.id;
    ({index, selectedId} = noticeSelection(notices, selectedId));
    refreshAt = Date.parse(data.nextCheckAt) || Date.now() + 300000;
    const updated = formatCheckTime(data.updatedAt);
    el('partial-schedule').firstChild.textContent = 'Данные неполные. ' + (updated ? 'Проверено ' + updated + '. ' : '');
    el('partial-schedule').hidden = data.complete !== false;
    if (notices.length) {
      renderNotice(true);
      if (shared) {
        map?.focusNotice();
        if (desktopLayout.matches) el('card').scrollIntoView({block: 'nearest'});
      }
    } else {
      syncMap();
      const checkTime = formatCheckTime(data.updatedAt);
      let detail = 'Выберите другой день или проверьте карту позже.';
      if (demo) detail = 'Выберите «Сегодня», чтобы посмотреть примеры отключений.';
      else if (checkTime) detail = 'Расписание проверено ' + checkTime + '.';
      if (!demo) detail += ' ' + SCHEDULE_NOTE;
      setCardMessage('На ' + formatDate(date, true) + ' объявлений нет', detail, false, 'Объявлений пока нет');
    }
  } catch (error) {
    if (request !== current) return;
    loadedDate = undefined;
    notices = [];
    selectedId = undefined;
    syncMap();
    refreshAt = Date.now() + 60000;
    const updated = formatCheckTime(error.updatedAt);
    setCardMessage('Не удалось проверить график', updated
      ? 'Последняя успешная проверка ' + updated + '.' : 'Попробуйте ещё раз или откройте календарь Чеченэнерго.', true);
  } finally {
    clearTimeout(timeout);
    if (request === current) el('card').setAttribute('aria-busy', 'false');
  }
}

function chooseDate(value) {
  if (value < today || value > lastDay || value === date) return;
  sharedNotice = undefined;
  map?.closePlacePopup();
  date = value;
  refreshSchedule();
}

function refreshAfterResume(event) {
  subscriptions.refreshAfterResume(Boolean(event));
  if (document.hidden || !mapStarted) return;
  const newToday = todayInGrozny();
  if (newToday !== today) {
    if (date === addDays(today, 1)) date = addDays(newToday, 1);
    else if (date < newToday) date = newToday;
    today = newToday;
    lastDay = addDays(today, 30);
    if (calendar.open) calendar.close();
    refreshSchedule();
  } else if (!demo && (event || Date.now() >= refreshAt) && el('card').getAttribute('aria-busy') === 'false') {
    refreshSchedule();
  }
}

function selectNotice(next) {
  if (next < 0 || next >= notices.length) return;
  index = next;
  selectedId = notices[index].id;
  renderNotice();
  map?.focusNotice();
  el('sheet-body').scrollTop = 0;
}

el('today').addEventListener('click', () => chooseDate(today));
el('tomorrow').addEventListener('click', () => chooseDate(addDays(today, 1)));
el('retry').addEventListener('click', refreshSchedule);
el('share-notice').addEventListener('click', event => {
  const item = notices[index];
  if (item) shareNotice(noticeShare(item, date, demo), telegram, event.currentTarget);
});
el('previous-notice').addEventListener('click', () => selectNotice(index - 1));
el('next-notice').addEventListener('click', () => selectNotice(index + 1));
el('peek-previous').addEventListener('click', () => selectNotice(index - 1));
el('peek-next').addEventListener('click', () => selectNotice(index + 1));
el('sheet-toggle').addEventListener('click', () => setSheetCollapsed(!sheetCollapsed));
el('zoom-in').addEventListener('click', () => map?.zoomBy(1));
el('zoom-out').addEventListener('click', () => map?.zoomBy(-1));
el('focus-zone').addEventListener('click', () => {
  if (!desktopLayout.matches) setSheetCollapsed(true);
  if (camera.focused) showOverview();
  else map?.focusNotice();
});
el('map-info-open').addEventListener('click', event => {
  event.stopPropagation();
  setMapInfoOpen(!mapInfoOpen);
});
document.addEventListener('click', event => {
  if (mapInfoOpen && !event.target.closest('.map-info-wrap')) setMapInfoOpen(false);
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    if (map?.hasPlacePopup()) {
      map.closePlacePopup();
    } else if (mapInfoOpen) {
      setMapInfoOpen(false);
      el('map-info-open').focus();
    }
  }
});
el('sidebar-collapse').addEventListener('click', () => setSidebarCollapsed(true));
el('sidebar-expand').addEventListener('click', () => setSidebarCollapsed(false));

// Touch gestures for mobile sheet: swipe up/down to expand/collapse, swipe left/right on peek bar to switch notice.
let touchStart = null;
el('card').addEventListener('touchstart', event => {
  if (desktopLayout.matches || event.touches.length !== 1) return;
  const touch = event.touches[0];
  touchStart = {
    x: touch.clientX,
    y: touch.clientY,
    onBar: Boolean(event.target.closest('.sheet-bar')),
    scrolledTop: el('sheet-body').scrollTop <= 0
  };
}, {passive: true});
el('card').addEventListener('touchend', event => {
  if (!touchStart || desktopLayout.matches) return;
  const touch = event.changedTouches[0];
  const dx = touch.clientX - touchStart.x;
  const dy = touch.clientY - touchStart.y;
  const absX = Math.abs(dx);
  const absY = Math.abs(dy);
  if (absY > 32 && absY > absX) {
    if (dy < 0 && sheetCollapsed) setSheetCollapsed(false);
    else if (dy > 0 && !sheetCollapsed && (touchStart.onBar || touchStart.scrolledTop)) setSheetCollapsed(true);
  } else if (sheetCollapsed && touchStart.onBar && absX > 42 && absX > absY * 1.3 && notices.length > 1) {
    selectNotice(dx < 0 ? index + 1 : index - 1);
  }
  touchStart = null;
}, {passive: true});

applyTheme();
desktopLayout.addEventListener('change', () => {
  desktopSchedule.placeControls();
  if (notices.length) renderNotice();
  else desktopSchedule.render([], 0);
  applyTheme();
  measureMap();
});
colorScheme.addEventListener('change', applyTheme);
installBotPromo(el('bot-promo'));
connectTelegram(webApp => {
  telegram = webApp;
  noticeSubscriptions.show(notices[index]);
  checkAdminAccess();
  applyTheme();
  telegram.onEvent('themeChanged', applyTheme);
  if (telegram.isVersionAtLeast('6.1')) {
    telegram.BackButton.onClick(() => {
      if (subscriptions.active || subscriptions.statsOpen) subscriptions.back();
      else if (calendar.open) calendar.close();
      else if (map?.hasPlacePopup()) map.closePlacePopup();
      else if (mapInfoOpen) setMapInfoOpen(false);
      else if (!desktopLayout.matches && !sheetCollapsed) setSheetCollapsed(true);
      else if (camera.focused) showOverview();
      else openSubscriptions();
    });
  }
  if (telegram.isVersionAtLeast('7.7')) telegram.disableVerticalSwipes();
  updateBackButton();
  telegram.ready();
  telegram.expand();
});
document.addEventListener('visibilitychange', refreshAfterResume);
// Align with Moscow minute boundaries, including midnight and the next source check.
function refreshOnMinute() {
  setTimeout(() => {
    refreshAfterResume();
    refreshOnMinute();
  }, 60000 - Date.now() % 60000 + 1000);
}
refreshOnMinute();

function measureMap() {
  if (el('map-screen').hidden) return;
  const container = el('map');
  const rect = container.getBoundingClientRect();
  let coveredTop = 0;
  let coveredBottom = 0;
  if (!desktopLayout.matches) {
    const tools = document.querySelector('.map-tools');
    if (tools) coveredTop = Math.max(0, tools.getBoundingClientRect().bottom - rect.top + 8);
    const cardRect = el('card').getBoundingClientRect();
    if (cardRect.height > 0) coveredBottom = Math.max(0, rect.bottom - cardRect.top + 8);
  }
  container.style.setProperty('--map-covered-top', Math.round(coveredTop) + 'px');
  container.style.setProperty('--map-covered-bottom', Math.round(coveredBottom) + 'px');
  map?.resize();
}
const observer = new ResizeObserver(measureMap);
observer.observe(el('card'));
observer.observe(el('map'));
measureMap();

async function startMap() {
  if (mapStarted) return;
  mapStarted = true;
  today = date = todayInGrozny();
  lastDay = addDays(today, 30);
  const sharedDate = query.get('date');
  if (isDateKey(sharedDate) && sharedDate >= today && sharedDate <= lastDay) {
    date = sharedDate;
    const notice = query.get('notice');
    if (/^[a-f0-9]{12}$/.test(notice)) sharedNotice = notice;
    setSheetCollapsed(false);
  }
  refreshSchedule();
  try {
    const {createOutageMap} = await import('./map.js');
    const tunerMod = tunerEnabled ? await import('./dot-tuner.js') : null;
    const outageStyle = tunerMod?.loadSavedOutageStyle();
    map = await createOutageMap(el('map'), {
      theme,
      outageStyle,
      desktopLayout,
      zoneApi,
      authenticated: () => demo || Boolean(initData()),
      onMove: updateCamera,
      onPopupChange: updateBackButton,
      onInteract() {
        if (mapInfoOpen) setMapInfoOpen(false);
        if (!desktopLayout.matches && !sheetCollapsed && !hasRetryError) setSheetCollapsed(true);
      },
      onSelect(id) {
        if (mapInfoOpen) setMapInfoOpen(false);
        const covers = item => item.zoneId === id || item.districtIds?.includes(id);
        const alreadySelected = selectedId !== undefined && covers(notices[index]);
        if (!alreadySelected) {
          const next = notices.findIndex(covers);
          if (next < 0) return false;
          index = next;
          selectedId = notices[index].id;
          renderNotice();
          if (desktopLayout.matches) el('card').scrollIntoView({block: 'nearest'});
          if (desktopLayout.matches && sidebarCollapsed) setSidebarCollapsed(false);
          if (!desktopLayout.matches) setSheetCollapsed(false);
          map.focusNotice('districts');
          return true;
        }
        return false;
      }
    });
    map.setTheme(theme);
    if (tunerMod) {
      dotTuner = tunerMod.installDotTuner(document.querySelector('.map-area'), {
        style: outageStyle,
        getTheme: () => theme,
        onStyleChange: next => map.setOutageStyle(next),
        onThemeToggle() {
          manualTheme = theme === 'dark' ? 'light' : 'dark';
          applyTheme();
        },
        onPauseChange: paused => map.setAnimationPaused(paused)
      });
    }
    syncMap();
    if (selectedId !== undefined) map.focusNotice();
  } catch (error) {
    console.warn('Карта недоступна', error);
    el('map-message').hidden = false;
    el('map-message').textContent = 'Не удалось открыть карту. Расписание остаётся доступным.';
    document.querySelector('.zoom').hidden = true;
    if (!desktopLayout.matches) setSheetCollapsed(false);
  }
}
const view = query.get('view');
checkAdminAccess();
if (view === 'subscriptions' || (view !== 'map' && isTelegramLaunch())) {
  openSubscriptions();
} else {
  el('map-screen').hidden = false;
  startMap();
}
