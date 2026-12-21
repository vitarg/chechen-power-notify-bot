import {formatDate, outageTime} from './dates.js';

export const moscowClock = new Intl.DateTimeFormat('ru-RU', {
  timeZone: 'Europe/Moscow', hour: '2-digit', minute: '2-digit'
});

// Match identifiers only. The title is useful for describing a partial outage,
// but even identical street or village names can refer to different places.
export function planFor(zone, mode, schedule, now = new Date()) {
  const events = [];
  const district = zone.kind === 'district' || Boolean(zone.districtMode);
  const street = zone.kind === 'street';
  const id = zone.mapId || ((street || district) && zone.groupId);
  const time = moscowClock.format(now);
  let complete = schedule?.complete === true;
  if (schedule?.outages?.length && (!zone.kind || ((district || street) && !id))) complete = false;
  for (const item of schedule?.outages || []) {
    const options = Array.isArray(item.subscriptionZones) ? item.subscriptionZones : [];
    const hasKeys = Array.isArray(item.matchKeys);
    const direct = hasKeys ? item.matchKeys.includes(zone.key) : options.some(option => option?.key === zone.key);
    const full = (district || street) && id && (item.fullDistrictIds?.includes(id) ||
      (item.fullDistrictIds == null && item.zoneId === id));
    const mentioned = district && id && (item.districtIds?.includes(id) || item.partialDistrictIds?.includes(id));
    if (!full && district && mode === 'full') {
      if ((direct || mentioned) && !item.fullDistrictIds && !item.partialDistrictIds?.includes(id)) complete = false;
      continue;
    }
    if (!direct && !full && !mentioned) {
      // The API omits street options for long lists. Geometry may be estimated
      // and cannot establish a subscription match.
      if (!hasKeys && !district && (!Array.isArray(item.subscriptionZones) ||
          options.some(option => !option?.key) ||
          (street && item.streets?.length && !options.some(option => option?.kind === 'street')))) {
        complete = false;
      }
      continue;
    }
    const interval = outageTime(item.startsAt, item.endsAt, item.durationText);
    const start = interval ? item.startsAt.slice(0, 5) : '99:99';
    const current = Boolean(interval && item.endsAt && (item.endDate
      ? (schedule.date === item.startDate ? start <= time : time < item.endsAt)
      : start <= time && time < item.endsAt.slice(0, 5)));
    let scope = '';
    if (full) scope = 'Весь район';
    else if (district) {
      const area = item.title.split(':');
      scope = item.districtIds?.length === 1 && area.length === 2 && area[1].trim().length <= 50
        ? area[1].trim() : '';
      if (!scope) scope = item.partialDistrictIds?.includes(id) ? 'Часть района' : 'Упомянут район';
    }
    if (!district && item.matchReasons?.[zone.key]) scope = item.matchReasons[zone.key];
    if (item.restrictions && !scope.includes(item.restrictions)) scope = [scope, item.restrictions].filter(Boolean).join(' · ');
    const label = item.endDate
      ? formatDate(item.startDate) + ' ' + item.startsAt + ' – ' + formatDate(item.endDate) + ' ' + item.endsAt
      : interval?.label || 'Время не указано';
    events.push({item, start, current, scope, label});
  }
  events.sort((a, b) => a.start.localeCompare(b.start));
  return {events, complete};
}
