import assert from 'node:assert/strict';
import test from 'node:test';
import {createZoneApi} from '../src/zone-api.js';
import {placeLabel, searchZones} from '../src/zone-search.js';
import {planFor} from '../src/subscription-schedule.js';

const streets = ['Ахматовский', 'Висаитовский'].map(district => ({
  name: 'улица Попова · ' + district + ' р-н', kind: 'street', subtitle: 'Грозный', aliases: ['попова']
}));
const villages = ['Веденский', 'Шалинский'].map(district => ({
  name: 'Белгатой (' + district + ' район)', kind: 'settlement'
}));

test('street search accepts short forms and city, preserves both namesakes and warns about house numbers', () => {
  for (const query of ['Попова', 'ул. Попова', 'ул.Попова', 'ул Попова', 'улица Попова', 'Грозный Попова']) {
    assert.deepEqual(searchZones(streets, query), {items: streets, house: false}, query);
  }
  for (const query of ['Попова 12', 'Попова, д. 12', 'г. Грозный, ул. Попова, 12а']) {
    assert.deepEqual(searchZones(streets, query), {items: streets, house: true}, query);
  }
  for (const query of ['Попова Ахматовский', 'ул. Попова (Ахматовский р-н)', 'Грозный, Ахматовский район, ул. Попова']) {
    assert.deepEqual(searchZones(streets, query).items, [streets[0]], query);
  }
  assert.deepEqual(placeLabel(streets[0]), {name: 'ул. Попова', detail: 'Ахматовский район'});
  assert.deepEqual(searchZones(streets, 'Ахматовский').items, []);
});

test('village namesakes show their districts and can be found with the district first or last', () => {
  assert.deepEqual(searchZones(villages, 'с. Белгатой').items, villages);
  assert.deepEqual(placeLabel(villages[1]), {name: 'Белгатой', detail: 'Шалинский район'});
  for (const query of ['Белгатой Шалинский', 'Шалинский район Белгатой']) {
    assert.deepEqual(searchZones(villages, query).items, [villages[1]], query);
  }
});

test('exact places come before prefixes and substrings, catalog aliases still work', () => {
  const zones = [{name: 'Новые Шали'}, {name: 'Шалинский район'}, {name: 'Шали'}];
  assert.deepEqual(searchZones(zones, 'г. Шали').items, zones.toReversed());
  const village = {name: 'Катар-Юрт', aliases: ['Катыр-Юрт']};
  assert.deepEqual(searchZones([village], 'катыр юрт').items, [village]);
});

function zoneApi(t, respond) {
  const original = globalThis.document;
  globalThis.document = {baseURI: 'https://local.test/miniapp/'};
  t.after(() => {
    if (original === undefined) delete globalThis.document;
    else globalThis.document = original;
  });
  t.mock.method(globalThis, 'fetch', async (_, options) => {
    const body = await respond(options.method || 'GET', options.body && JSON.parse(options.body));
    return Response.json(body);
  });
  return createZoneApi({demo: false, initData: () => 'test'});
}

const zone = {key: 'district', name: 'Ахматовский район'};
const full = {...zone, districtMode: 'full'};

test('lost replies trigger a fresh check for add, mode change, unsubscribe and undo with original mode', async t => {
  let saved = [];
  let checks = 0;
  const api = zoneApi(t, (method, body) => {
    if (method === 'GET') return {zones: [zone], subscriptions: saved};
    saved = method === 'DELETE' ? [] : [{...zone, districtMode: body.districtMode || 'all'}];
    throw new TypeError('Response lost');
  });
  await api.load();
  const options = {onCheck: () => checks++};
  await api.subscribe(zone.key, options);
  assert.equal(api.getCached().subscriptions[0].districtMode, 'all');
  await api.setDistrictMode(zone.key, 'full', options);
  assert.deepEqual(api.getCached().subscriptions, [full]);
  await api.unsubscribe(zone.key, options);
  assert.deepEqual(api.getCached().subscriptions, []);
  await api.subscribe(zone.key, {...options, districtMode: 'full'});
  assert.deepEqual(api.getCached().subscriptions, [full]);
  assert.equal(checks, 4);
});

test('a failed write cannot be reported as a successful subscription or mode change', async t => {
  const api = zoneApi(t, method => {
    if (method === 'GET') return {zones: [zone], subscriptions: [full]};
    throw new TypeError('Network failure');
  });
  await api.load();
  await assert.rejects(api.setDistrictMode(zone.key, 'all'), /Network failure/);
  await assert.rejects(api.unsubscribe(zone.key), /Network failure/);
  await assert.rejects(api.subscribe('other'), /Network failure/);
  assert.deepEqual(api.getCached().subscriptions, [full]);
});

test('an older list or lost-reply check does not overwrite a concurrent subscription', async t => {
  const other = {key: 'city', name: 'Шали'};
  const zones = [zone, other];
  const pending = [];
  const api = zoneApi(t, (method, body) => {
    if (method === 'GET') return new Promise(resolve => pending.push(resolve));
    if (body.key === zone.key) throw new TypeError('Response lost');
    return {subscription: other};
  });
  const initial = api.load();
  pending.shift()({zones, subscriptions: []});
  await initial;
  const stale = api.load();
  const lost = api.subscribe(zone.key);
  await api.subscribe(other.key);
  assert.equal(pending.length, 2);
  pending.pop()({zones, subscriptions: [full]});
  await lost;
  pending.pop()({zones, subscriptions: []});
  assert.deepEqual((await stale).subscriptions, [other, full]);
  assert.deepEqual(api.getCached().subscriptions, [other, full]);
});

test('district mode and full coverage apply to the right street, even with namesakes', () => {
  const district = {...zone, kind: 'district', mapId: 'akhmatovsky'};
  const street = {...streets[0], key: 'first', groupId: district.mapId};
  const other = {...streets[1], key: 'second', groupId: 'visaitovsky'};
  const partial = {
    title: 'Ахматовский район: ул. Попова', startsAt: '09:00', endsAt: '12:00',
    districtIds: [district.mapId], partialDistrictIds: [district.mapId], fullDistrictIds: [],
    subscriptionZones: [district, street]
  };
  const whole = {
    title: 'Весь Ахматовский район', startsAt: '12:00', endsAt: '16:00',
    fullDistrictIds: [district.mapId], subscriptionZones: []
  };
  const schedule = {complete: true, outages: [whole, partial]};
  const now = new Date('2026-12-20T09:00:00Z'); // noon in Grozny
  const plan = planFor(district, 'all', schedule, now);
  assert.deepEqual(plan.events.map(e => [e.scope, e.current]), [['ул. Попова', false], ['Весь район', true]]);
  assert.deepEqual(planFor(district, 'full', schedule).events.map(e => e.item), [whole]);
  assert.deepEqual(planFor(street, undefined, schedule).events.map(e => e.item), [partial, whole]);
  assert.deepEqual(planFor(other, undefined, schedule), {complete: true, events: []});
});

test('partial schedules keep matching estimates and never confirm an empty list for uncertain coverage', () => {
  const village = {...villages[0], kind: 'settlement', key: 'v1'};
  const item = {
    title: village.name, startsAt: '10:00', endsAt: null, durationText: '2 часа',
    subscriptionZones: [village], districtIds: ['веденский']
  };
  const schedule = {complete: false, outages: [item]};
  const plan = planFor(village, undefined, schedule);
  assert.equal(plan.complete, false);
  assert.equal(plan.events[0].label, 'с 10:00, ориентировочно на 2 часа');
  assert.equal(plan.events[0].current, false);
  assert.deepEqual(planFor({...village, key: 'v2'}, undefined, schedule), {complete: false, events: []});
  const withoutKeys = {...item, streets: [{label: 'ул. Попова'}], subscriptionZones: []};
  assert.deepEqual(planFor({...streets[0], key: 'street', mapId: 'a'}, undefined,
    {complete: true, outages: [withoutKeys]}), {complete: false, events: []});
});

test('401 retries once with fresh Telegram data and stops when the session is still expired', async t => {
  const original = globalThis.document;
  globalThis.document = {baseURI: 'https://local.test/miniapp/'};
  t.after(() => {
    if (original === undefined) delete globalThis.document;
    else globalThis.document = original;
  });
  let raw = 'launch';
  const api = createZoneApi({demo: false, initData: () => raw});
  const calls = [];
  t.mock.method(globalThis, 'fetch', async (url, {headers, body}) => {
    calls.push([headers.Authorization, body && JSON.parse(body)]);
    raw = 'bridge';
    if (calls.length === 2) return Response.json({subscription: full});
    return new Response(null, {status: 401});
  });
  await api.subscribe(zone.key, {districtMode: 'full'});
  await assert.rejects(api.loadSettings(), {status: 401});
  const payload = {key: zone.key, districtMode: 'full'};
  assert.deepEqual(calls, [['tma launch', payload], ['tma bridge', payload], ['tma bridge', undefined]]);
});

test('subscription plan uses all matched street keys even without buttons', () => {
  const keys = Array.from({length: 9}, (_, i) => 'street' + i);
  const zone = {...streets[0], key: keys[8], mapId: 'akhmatovsky'};
  const item = {startsAt: '09:00', endsAt: '16:00', subscriptionZones: [], matchKeys: keys,
    streets: [{label: 'ул. Попова'}], matchReasons: {[zone.key]: 'Район не уточнён'}};
  const schedule = {complete: true, outages: [item]};
  const plan = planFor(zone, undefined, schedule);
  assert.equal(plan.events[0].scope, 'Район не уточнён');
  assert.deepEqual(planFor({...zone, key: 'other'}, undefined, schedule), {complete: true, events: []});
});
