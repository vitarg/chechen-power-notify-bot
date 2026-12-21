import {formatDate, outageTime} from './dates.js';

const fullDate = day => formatDate(day, true) + ' ' + day.slice(0, 4);

export function noticeShare(item, date, demo = false) {
  // Build a public URL from scratch. The launch URL may contain Telegram credentials.
  const map = new URL('https://net-sveta.ru/');
  map.searchParams.set('date', date);
  const suffix = item.id.slice(-12);
  if (/^[a-f0-9]{12}$/.test(suffix)) map.searchParams.set('notice', suffix);

  const time = outageTime(item.startsAt, item.endsAt, item.durationText);
  const when = item.endDate
    ? fullDate(item.startDate) + ' ' + item.startsAt + ' – ' + fullDate(item.endDate) + ' ' + item.endsAt
    : fullDate(date) + ' · ' + (time?.label || 'Время не указано');
  let area = item.title;
  if (item.restrictions && !area.includes(item.restrictions)) area += ' · ' + item.restrictions;
  if (item.partialDistrictIds?.length && !/(^|\s)част/iu.test(area)) area = 'Частично · ' + area;
  area = area.trim().replace(/\s+/g, ' ');
  if (area.length > 200) area = Array.from(area).slice(0, 199).join('').replace(/\s+\S*$/, '') + '…';
  const heading = demo ? 'Пример отключения света' : 'Плановое отключение света';
  const text = heading + '\n' + when + ' МСК\n' + area +
    '\n\nУведомления: https://t.me/chechen_energy_notify_bot?start=share';
  return {url: map.href, text};
}

export async function shareNotice({url, text}, telegram, button) {
  if (telegram?.openTelegramLink && telegram.isVersionAtLeast('6.1')) {
    try {
      telegram.openTelegramLink('https://t.me/share/url?url=' + encodeURIComponent(url) +
        '&text=' + encodeURIComponent(text));
      return;
    } catch { /* Try the system share sheet. */ }
  }
  const message = text + '\nКарта: ' + url;
  if (navigator.share) {
    try {
      await navigator.share({text: message});
      return;
    } catch (error) {
      if (error.name === 'AbortError') return;
    }
  }
  try {
    await navigator.clipboard.writeText(message);
    button.textContent = 'Скопировано';
    setTimeout(() => { button.textContent = 'Поделиться'; }, 2000);
  } catch {
    window.prompt('Скопируйте сообщение', message);
  }
}
