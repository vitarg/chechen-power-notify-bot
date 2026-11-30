const moscowDate = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Europe/Moscow', year: 'numeric', month: '2-digit', day: '2-digit'
});
const shortDate = new Intl.DateTimeFormat('ru-RU', {day: 'numeric', month: 'short', timeZone: 'UTC'});
const longDate = new Intl.DateTimeFormat('ru-RU', {day: 'numeric', month: 'long', timeZone: 'UTC'});
const monthTitle = new Intl.DateTimeFormat('ru-RU', {year: 'numeric', month: 'long', timeZone: 'UTC'});
const checkTime = new Intl.DateTimeFormat('ru-RU', {
  day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Moscow'
});

export function todayInGrozny(now = new Date()) {
  return moscowDate.format(now);
}

// Date keys denote calendar days in Grozny. UTC arithmetic keeps them independent of the viewer's timezone.
function utcDay(key) {
  return new Date(key + 'T00:00:00Z');
}

export function isDateKey(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = utcDay(value);
  return Number.isFinite(date.getTime()) && date.toISOString().startsWith(value);
}

export function timeInterval(start, end) {
  const clock = /^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?$/;
  if (typeof start !== 'string' || typeof end !== 'string' || !clock.test(start) || !clock.test(end)) return '';
  return start.slice(0, 5) + '–' + end.slice(0, 5);
}

export function addDays(key, offset) {
  const day = utcDay(key);
  day.setUTCDate(day.getUTCDate() + offset);
  return day.toISOString().slice(0, 10);
}

export function formatDate(key, long = false) {
  return (long ? longDate : shortDate).format(utcDay(key));
}

export function formatCheckTime(value) {
  const time = new Date(value);
  return value && Number.isFinite(time.getTime()) ? checkTime.format(time) + ' мск' : '';
}

export function calendarPage(month, offset = 0) {
  const first = utcDay(month + '-01');
  first.setUTCMonth(first.getUTCMonth() + offset);
  const next = new Date(first);
  next.setUTCMonth(next.getUTCMonth() + 1);
  return {
    month: first.toISOString().slice(0, 7),
    title: monthTitle.format(first).replace(/\s*г\.$/, ''),
    leading: (first.getUTCDay() + 6) % 7,
    days: Math.round((next - first) / 86_400_000)
  };
}
