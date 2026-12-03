import {DEMO_DISTRICT_SUBSCRIPTION} from './schedule.js';
import {todayInGrozny} from './dates.js';

export function createZoneApi({demo, initData}) {
  // Match the Figma example in the map's explicitly enabled demo mode.
  const example = {
    key: 'demo-alkhan-churt', name: 'Алхан-Чурт', kind: 'zone', lastMentionedOn: '2026-07-29',
    example: {date: '2026-07-29', start: '10:00', end: '15:30', text: 'Часть г. Грозного: п.Алхан-Чурт'}
  };
  let demoSubscriptions = [];
  const district = {...DEMO_DISTRICT_SUBSCRIPTION, kind: 'district', subtitle: 'Грозный', lastMentionedOn: todayInGrozny(),
    example: {date: todayInGrozny(), start: '10:00', end: '14:00', text: 'Весь Шейх-Мансуровский район'}};
  const street = {
    key: 'demo-street-popova', name: 'улица Попова · Ахматовский р-н', kind: 'street', subtitle: 'Грозный',
    aliases: ['попова']
  };
  const demoZones = [district, example, street];

  async function request(key, method = 'POST') {
    const headers = {Accept: 'application/json', Authorization: 'tma ' + initData()};
    const options = {headers, cache: 'no-store', redirect: 'error'};
    if (key !== undefined) {
      headers['Content-Type'] = 'application/json';
      options.method = method;
      options.body = JSON.stringify({key});
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    try {
      const result = await fetch(new URL('api/zones', document.baseURI), {...options, signal: controller.signal});
      if (!result.ok) throw Object.assign(new Error('Zone request failed'), {status: result.status});
      const data = await result.json();
      if (method === 'DELETE') {
        if (data?.removedKey !== key) throw new Error('Unconfirmed removal');
      } else if (key !== undefined) {
        if (data?.subscription?.key !== key) throw new Error('Unconfirmed subscription');
      } else {
        const validZones = list => Array.isArray(list) && list.every(item =>
          typeof item?.key === 'string' && item.key.trim() && typeof item.name === 'string' && item.name.trim());
        if (!validZones(data?.zones) || !validZones(data?.subscriptions)) throw new Error('Invalid zone list');
      }
      return data;
    } finally {
      clearTimeout(timer);
    }
  }

  return {
    async load() {
      return demo ? {zones: demoZones, subscriptions: demoSubscriptions} : request();
    },
    async subscribe(key) {
      if (!demo) return request(key);
      const zone = demoZones.find(item => item.key === key);
      if (!zone) throw Object.assign(new Error('Unknown demo zone'), {status: 409});
      const subscription = {key, name: zone.name};
      if (!demoSubscriptions.some(item => item.key === key)) demoSubscriptions = [...demoSubscriptions, subscription];
      return {subscription};
    },
    async unsubscribe(key) {
      if (!demo) return request(key, 'DELETE');
      demoSubscriptions = demoSubscriptions.filter(zone => zone.key !== key);
      return {removedKey: key};
    }
  };
}
