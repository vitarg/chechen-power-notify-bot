import {DEMO_DISTRICT_SUBSCRIPTION} from './schedule.js';
import {todayInGrozny} from './dates.js';

async function buildDemoZones() {
  const [{default: districts}, {default: municipalities}, {default: settlements}, {default: roads}] = await Promise.all([
    import('./geo/districts.json', {with: {type: 'json'}}),
    import('./geo/municipal-districts.json', {with: {type: 'json'}}),
    import('./geo/settlements.json', {with: {type: 'json'}}),
    import('../../app/data/grozny_streets.json', {with: {type: 'json'}}),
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

  // The map can contain several geometries for the same street.
  const streetZones = new Map();
  const districtNames = new Map(districts.features.map(area => [area.id, area.properties.name]));
  for (const {name, districtId} of roads.streets) {
    const type = /(?:^| )(?:улица|переулок|бульвар|шоссе|проезд|проспект)(?= |$)/giu;
    if (name.match(type)?.length !== 1) continue;
    const key = districtId === 'akhmatovsky' && name === 'улица Попова'
      ? 'demo-street-popova' : 'demo-street-' + districtId + '-' + name;
    const district = districtNames.get(districtId).replace(/ район$/u, ' р-н');
    streetZones.set(key, {
      key, name: name + ' · ' + district, kind: 'street', subtitle: 'Грозный',
      mapId: districtId, groupId: districtId, aliases: [name.replace(type, '').trim()],
    });
  }
  const zones = [...districtZones, example, ...settlementZones, ...streetZones.values()];
  const groznyKey = settlementZones.find(item => item.name === 'Грозный')?.key;
  const popular = [
    {key: DEMO_DISTRICT_SUBSCRIPTION.key, subscribers: 18},
    {key: 'demo-district-akhmatovsky', subscribers: 14},
    ...(groznyKey ? [{key: groznyKey, subscribers: 12}] : []),
    {key: 'demo-alkhan-churt', subscribers: 9},
    {key: 'demo-district-веденский', subscribers: 7},
  ];

  return {zones, popular};
}

export function createZoneApi({demo, initData}) {
  let demoData;
  let demoSubscriptions = [];
  let demoSettings = {remindersEnabled: true, quietHoursStart: null, quietHoursEnd: null};
  let cached = null;
  let inflight = null;
  let revision = 0;
  const listeners = new Set();

  function notify() {
    if (!cached) return;
    const snapshot = {zones: cached.zones, subscriptions: cached.subscriptions, popular: cached.popular};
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

  function applyChange(key, subscription) {
    if (!cached) return;
    revision++;
    const subscriptions = cached.subscriptions.slice();
    const index = subscriptions.findIndex(item => item.key === key);
    if (subscription) subscriptions[index < 0 ? subscriptions.length : index] = subscription;
    else if (index >= 0) subscriptions.splice(index, 1);
    cached = {...cached, subscriptions};
    notify();
  }

  async function change(key, method, districtMode, onCheck) {
    let result;
    try {
      result = await request(key, method, districtMode ? {districtMode} : null);
    } catch (error) {
      if (error.status && error.status < 500) throw error;
      // The write may have committed before the connection dropped. A cached
      // list or an older in-flight GET cannot confirm it. Merge only this key.
      onCheck?.();
      const current = await request();
      const subscription = current.subscriptions.find(item => item.key === key);
      applyChange(key, subscription);
      const confirmed = method === 'DELETE'
        ? !subscription
        : subscription && (!districtMode || subscription.districtMode === districtMode);
      if (!confirmed) throw error;
      return subscription ? {subscription} : {removedKey: key};
    }
    applyChange(key, result.subscription);
    return result;
  }

  return {
    getCached() {
      return cached ? {zones: cached.zones, subscriptions: cached.subscriptions, popular: cached.popular} : null;
    },
    onChange(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    async load({useCache = false} = {}) {
      if (useCache && cached) {
        return {zones: cached.zones, subscriptions: cached.subscriptions, popular: cached.popular};
      }
      if (demo) {
        demoData ??= await buildDemoZones();
        cached = {zones: demoData.zones, subscriptions: [...demoSubscriptions], popular: demoData.popular};
        notify();
        return {zones: cached.zones, subscriptions: cached.subscriptions, popular: cached.popular};
      }
      if (!inflight) {
        const startedAt = revision;
        inflight = request().then(data => {
          if (startedAt !== revision) return cached;
          const popular = Array.isArray(data.popular) ? data.popular : [];
          cached = {zones: data.zones, subscriptions: data.subscriptions, popular};
          notify();
          return {zones: cached.zones, subscriptions: cached.subscriptions, popular: cached.popular};
        }).finally(() => {
          inflight = null;
        });
      }
      return inflight;
    },
    async subscribe(key, {districtMode, onCheck} = {}) {
      if (demo) {
        demoData ??= await buildDemoZones();
        const zone = demoData.zones.find(item => item.key === key);
        if (!zone) throw Object.assign(new Error('Unknown demo zone'), {status: 409});
        const subscription = {key, name: zone.name, ...(zone.kind === 'district' ? {districtMode: districtMode || 'all'} : {})};
        if (!demoSubscriptions.some(item => item.key === key)) demoSubscriptions = [...demoSubscriptions, subscription];
        cached = {zones: demoData.zones, subscriptions: [...demoSubscriptions], popular: demoData.popular};
        notify();
        return {subscription};
      }
      return change(key, 'POST', districtMode, onCheck);
    },
    async setDistrictMode(key, districtMode, {onCheck} = {}) {
      if (demo) {
        demoData ??= await buildDemoZones();
        const existing = demoSubscriptions.find(item => item.key === key);
        if (!existing) throw Object.assign(new Error('Unknown demo subscription'), {status: 404});
        const updated = {...existing, districtMode};
        demoSubscriptions = demoSubscriptions.map(item => item.key === key ? updated : item);
        cached = {zones: demoData.zones, subscriptions: [...demoSubscriptions], popular: demoData.popular};
        notify();
        return {subscription: updated};
      }
      return change(key, 'PATCH', districtMode, onCheck);
    },
    async loadOutageStats(days = '30') {
      if (demo) {
        const mult = days === 'all' ? 3 : days === '90' ? 2 : 1;
        return {
          period: days === 'all' ? 'all' : `${days}d`,
          days: days === 'all' ? null : Number(days),
          totalSegments: 24 * mult,
          totalOutageDays: 14 * mult,
          districts: [
            {key: DEMO_DISTRICT_SUBSCRIPTION.key, name: 'Шейх-Мансуровский район', subtitle: 'Грозный', outages: 6 * mult, totalHours: 34.5 * mult, fullOutages: 2 * mult},
            {key: 'demo-district-akhmatovsky', name: 'Ахматовский район', subtitle: 'Грозный', outages: 5 * mult, totalHours: 28 * mult, fullOutages: 1 * mult},
            {key: 'demo-district-веденский', name: 'Веденский район', subtitle: 'Муниципальный район', outages: 4 * mult, totalHours: 24 * mult, fullOutages: 0},
          ],
          settlements: [
            {key: 'demo-alkhan-churt', name: 'Алхан-Чурт', outages: 4 * mult, totalHours: 22 * mult},
          ],
          streets: [
            {key: 'demo-street-popova', name: 'улица Попова · Ахматовский р-н', subtitle: 'Грозный', outages: 3 * mult, totalHours: 16.5 * mult},
          ],
        };
      }
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 15000);
      try {
        const url = new URL('api/stats?days=' + encodeURIComponent(String(days)), document.baseURI);
        const result = await fetch(url, {headers: {Accept: 'application/json'}, signal: controller.signal});
        if (!result.ok) throw Object.assign(new Error('Stats request failed'), {status: result.status});
        return await result.json();
      } finally {
        clearTimeout(timer);
      }
    },
    async loadSettings() {
      if (demo) return {settings: {...demoSettings}};
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 15000);
      try {
        const result = await fetch(new URL('api/settings', document.baseURI), {
          headers: {Accept: 'application/json', Authorization: 'tma ' + initData()},
          cache: 'no-store',
          redirect: 'error',
          signal: controller.signal,
        });
        if (!result.ok) throw Object.assign(new Error('Settings request failed'), {status: result.status});
        return await result.json();
      } finally {
        clearTimeout(timer);
      }
    },
    async updateSettings(patch) {
      if (demo) {
        demoSettings = {...demoSettings, ...patch};
        return {settings: {...demoSettings}};
      }
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 15000);
      try {
        const result = await fetch(new URL('api/settings', document.baseURI), {
          method: 'PATCH',
          headers: {
            Accept: 'application/json',
            'Content-Type': 'application/json',
            Authorization: 'tma ' + initData(),
          },
          cache: 'no-store',
          redirect: 'error',
          body: JSON.stringify(patch),
          signal: controller.signal,
        });
        if (!result.ok) throw Object.assign(new Error('Settings update failed'), {status: result.status});
        return await result.json();
      } finally {
        clearTimeout(timer);
      }
    },
    async unsubscribe(key, {onCheck} = {}) {
      if (demo) {
        demoData ??= await buildDemoZones();
        demoSubscriptions = demoSubscriptions.filter(zone => zone.key !== key);
        cached = {zones: demoData.zones, subscriptions: [...demoSubscriptions], popular: demoData.popular};
        notify();
        return {removedKey: key};
      }
      return change(key, 'DELETE', undefined, onCheck);
    }
  };
}
