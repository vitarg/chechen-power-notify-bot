import {isDateKey, outageTime} from './dates.js';
import {readNoticeStreets} from './notice-streets.js';

export const SCHEDULE_NOTE = 'Показываем только плановый график Чеченэнерго. Аварии и внеплановые отключения в него не попадают.';

export const DEMO_ZONE = 'sheikh-mansurovsky';
export const DEMO_DISTRICT_SUBSCRIPTION = {key: 'demo-sheikh-mansurovsky', name: 'Шейх-Мансуровский район'};

export async function loadSchedule(date, {today, demo, signal}) {
  if (demo) {
    return {
      date, complete: true,
      outages: date === today ? [{
        id: 'demo-district', title: 'Весь Шейх-Мансуровский район', zoneId: DEMO_ZONE,
        subscriptionZones: [DEMO_DISTRICT_SUBSCRIPTION],
        startsAt: '10:00', endsAt: '14:00', sourceUrl: null, districtIds: [DEMO_ZONE], fullDistrictIds: [DEMO_ZONE]
      }, {
        id: 'demo-naursky', title: 'Наурский район: станица Калиновская', zoneId: null,
        subscriptionZones: [],
        startsAt: '09:00', endsAt: '12:00', sourceUrl: null, districtIds: ['наурский'], fullDistrictIds: [], partialDistrictIds: ['наурский']
      }, {
        id: 'demo-vedensky', title: 'Весь Веденский район', zoneId: null,
        subscriptionZones: [],
        startsAt: '12:00', endsAt: '16:00', sourceUrl: null, districtIds: ['веденский'], fullDistrictIds: ['веденский']
      }] : []
    };
  }
  const url = new URL('api/outages', document.baseURI);
  url.searchParams.set('date', date);
  const response = await fetch(url, {signal, cache: 'no-store', headers: {Accept: 'application/json'}});
  if (!response.ok) {
    const error = new Error('Schedule unavailable: ' + response.status);
    if (response.status === 503) error.updatedAt = (await response.json().catch(() => null))?.updatedAt;
    throw error;
  }
  const data = await response.json();
  if (data?.date !== date || !Array.isArray(data.outages)) throw new Error('Invalid schedule response');
  const outages = data.outages.filter(item =>
    typeof item?.title === 'string' && item.title.trim() &&
    typeof item.id === 'string' && item.id.trim() &&
    ['districtIds', 'fullDistrictIds', 'partialDistrictIds'].every(key =>
      item[key] == null || (Array.isArray(item[key]) && item[key].every(id => typeof id === 'string'))));
  const complete = data.complete !== false && outages.length === data.outages.length &&
    outages.every(item => outageTime(item.startsAt, item.endsAt, item.durationText));
  for (const item of outages) {
    if ('streets' in item) item.streets = readNoticeStreets(item.streets);
  }
  if (!outages.length && !complete) throw new Error('Incomplete schedule');
  return {...data, outages, complete, availableThrough:
    isDateKey(data.availableThrough) && data.availableThrough >= date ? data.availableThrough : undefined};
}
