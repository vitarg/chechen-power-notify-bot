import {DEMO_DISTRICT_SUBSCRIPTION} from './schedule.js';
import {todayInGrozny} from './dates.js';

async function buildDemoZones() {
  const [{default: districts}, {default: municipalities}, {default: settlements}] = await Promise.all([
    import('./geo/districts.json', {with: {type: 'json'}}),
    import('./geo/municipal-districts.json', {with: {type: 'json'}}),
    import('./geo/settlements.json', {with: {type: 'json'}}),
  ]);
  const today = todayInGrozny();
  const example = {
    key: 'demo-alkhan-churt',
    name: 'Алхан-Чурт',
    kind: 'zone',
    lastMentionedOn: '2026-07-29',
    example: {date: '2026-07-29', start: '10:00', end: '15:30', text: 'Часть г. Грозного: п.Алхан-Чурт'},
  };
  const districtZones = [
    ...districts.features.map(area => {
      const isDemo = area.id === 'sheikh-mansurovsky';
      return {
        key: isDemo ? DEMO_DISTRICT_SUBSCRIPTION.key : `demo-district-${area.id}`,
        name: area.properties.name,
        kind: 'district',
        subtitle: 'Грозный',
        mapId: area.id,
        groupId: 'грозный',
        ...(isDemo ? {
          lastMentionedOn: today,
          example: {date: today, start: '10:00', end: '14:00', text: 'Весь Шейх-Мансуровский район'},
        } : {}),
      };
    }),
    ...municipalities.features.map(area => ({
      key: `demo-district-${area.id}`,
      name: area.properties.name,
      kind: 'district',
      subtitle: 'Муниципальный район',
      mapId: area.id,
      groupId: area.id,
    })),
  ];

  const counts = new Map();
  for (const place of settlements.features) {
    const key = place.properties.name.toLocaleLowerCase('ru').replaceAll('ё', 'е');
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  const slugifyDistrict = value => String(value || '')
    .toLocaleLowerCase('ru')
    .replaceAll('ё', 'е')
    .replace(/^городской\s+округ\s+/u, '')
    .replace(/\s+(?:муниципальн[а-я]+\s+)?(?:район|р-н)(?:а|е|ов|ах|ы)?$/u, '')
    .trim();

  const settlementZones = settlements.features.map(place => {
    const {name, district, aliases} = place.properties;
    const folded = name.toLocaleLowerCase('ru').replaceAll('ё', 'е');
    const homonym = (counts.get(folded) || 0) > 1 && Boolean(district);
    const groupId = slugifyDistrict(district);
    return {
      key: `demo-place-${place.id}`,
      name: homonym ? `${name} (${district})` : name,
      kind: 'settlement',
      ...(groupId ? {groupId} : {}),
      ...(homonym ? {} : district ? {subtitle: district === 'городской округ Грозный' ? 'Грозный' : district} : {}),
      ...(Array.isArray(aliases) && aliases.length ? {aliases} : {}),
    };
  });

  const street = {
    key: 'demo-street-popova',
    name: 'улица Попова · Ахматовский р-н',
    kind: 'street',
    subtitle: 'Грозный',
    mapId: 'akhmatovsky',
    groupId: 'akhmatovsky',
    aliases: ['попова'],
  };

  return [...districtZones, example, ...settlementZones, street];
}

export function createZoneApi({demo, initData}) {
  let demoZones;
  let demoSubscriptions = [];
  let cached = null;
  let inflight = null;
  const listeners = new Set();

  function notify() {
    if (!cached) return;
    const snapshot = {zones: cached.zones, subscriptions: cached.subscriptions};
    for (const listener of listeners) listener(snapshot);
  }

  async function request(key, method = 'POST', extra = null) {
    const headers = {Accept: 'application/json', Authorization: 'tma ' + initData()};
    const options = {headers, cache: 'no-store', redirect: 'error'};
    if (key !== undefined) {
      headers['Content-Type'] = 'application/json';
      options.method = method;
      options.body = JSON.stringify(extra ? {key, ...extra} : {key});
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
    getCached() {
      return cached ? {zones: cached.zones, subscriptions: cached.subscriptions} : null;
    },
    onChange(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    async load({useCache = false} = {}) {
      if (useCache && cached) return {zones: cached.zones, subscriptions: cached.subscriptions};
      if (demo) {
        demoZones ??= await buildDemoZones();
        cached = {zones: demoZones, subscriptions: [...demoSubscriptions]};
        notify();
        return {zones: cached.zones, subscriptions: cached.subscriptions};
      }
      if (!inflight) {
        inflight = request().then(data => {
          cached = {zones: data.zones, subscriptions: data.subscriptions};
          notify();
          return {zones: cached.zones, subscriptions: cached.subscriptions};
        }).finally(() => {
          inflight = null;
        });
      }
      return inflight;
    },
    async subscribe(key) {
      if (demo) {
        demoZones ??= await buildDemoZones();
        const zone = demoZones.find(item => item.key === key);
        if (!zone) throw Object.assign(new Error('Unknown demo zone'), {status: 409});
        const subscription = {key, name: zone.name, ...(zone.kind === 'district' ? {districtMode: 'all'} : {})};
        if (!demoSubscriptions.some(item => item.key === key)) demoSubscriptions = [...demoSubscriptions, subscription];
        cached = {zones: demoZones, subscriptions: [...demoSubscriptions]};
        notify();
        return {subscription};
      }
      const data = await request(key);
      if (cached && !cached.subscriptions.some(item => item.key === key)) {
        cached = {zones: cached.zones, subscriptions: [...cached.subscriptions, data.subscription]};
        notify();
      }
      return data;
    },
    async setDistrictMode(key, districtMode) {
      if (demo) {
        demoZones ??= await buildDemoZones();
        const existing = demoSubscriptions.find(item => item.key === key);
        if (!existing) throw Object.assign(new Error('Unknown demo subscription'), {status: 404});
        const updated = {...existing, districtMode};
        demoSubscriptions = demoSubscriptions.map(item => item.key === key ? updated : item);
        cached = {zones: demoZones, subscriptions: [...demoSubscriptions]};
        notify();
        return {subscription: updated};
      }
      const data = await request(key, 'PATCH', {districtMode});
      if (cached) {
        cached = {
          zones: cached.zones,
          subscriptions: cached.subscriptions.map(item => item.key === key ? data.subscription : item),
        };
        notify();
      }
      return data;
    },
    async unsubscribe(key) {
      if (demo) {
        demoZones ??= await buildDemoZones();
        demoSubscriptions = demoSubscriptions.filter(zone => zone.key !== key);
        cached = {zones: demoZones, subscriptions: [...demoSubscriptions]};
        notify();
        return {removedKey: key};
      }
      const data = await request(key, 'DELETE');
      if (cached) {
        cached = {zones: cached.zones, subscriptions: cached.subscriptions.filter(item => item.key !== key)};
        notify();
      }
      return data;
    }
  };
}
