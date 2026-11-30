export const DEMO_ZONE = 'sheikh-mansurovsky';

export async function loadSchedule(date, {today, demo, signal}) {
  if (demo) {
    return {
      date,
      outages: date === today ? [{
        id: 'demo-district', title: 'Шейх-Мансуровский район', zoneId: DEMO_ZONE,
        startsAt: '10:00', endsAt: '14:00', sourceUrl: null
      }] : []
    };
  }
  const url = new URL('api/outages', document.baseURI);
  url.searchParams.set('date', date);
  const response = await fetch(url, {signal, cache: 'no-store', headers: {Accept: 'application/json'}});
  if (!response.ok) throw new Error('Schedule unavailable: ' + response.status);
  const data = await response.json();
  if (data.date !== date || !Array.isArray(data.outages)) throw new Error('Invalid schedule response');
  return data;
}
