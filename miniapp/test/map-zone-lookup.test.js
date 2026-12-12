import assert from 'node:assert/strict';
import test from 'node:test';
import districts from '../src/geo/districts.json' with {type: 'json'};
import municipalities from '../src/geo/municipal-districts.json' with {type: 'json'};
import settlements from '../src/geo/settlements.json' with {type: 'json'};
import {createMapStyle} from '../src/map-style.js';
import {findCatalogZoneForMapTarget} from '../src/map-zone-lookup.js';
import {createZoneApi} from '../src/zone-api.js';
import {buildZoneTree} from '../src/zone-tree.js';

test('map style exposes hit layers for all city and municipal districts and picked highlight', () => {
  const layers = createMapStyle('light', '/miniapp/').layers;
  const ids = new Set(layers.map(layer => layer.id));
  for (const id of ['municipal-district-hit', 'city-district-hit', 'picked-district-fill', 'picked-district-outline']) {
    assert.ok(ids.has(id), id);
  }
});

test('every mapped district, settlement (including homonyms), and Grozny street resolves in the zone catalog', async () => {
  const api = createZoneApi({demo: true, initData: () => ''});
  const {zones} = await api.load();

  for (const area of [...districts.features, ...municipalities.features]) {
    const matched = findCatalogZoneForMapTarget({kind: 'district', id: area.id, name: area.properties.name}, zones);
    assert.ok(matched, `district ${area.id} should match`);
    assert.equal(matched.mapId, area.id);
  }

  for (const place of settlements.features) {
    const matched = findCatalogZoneForMapTarget(
      {kind: 'settlement', name: place.properties.name, district: place.properties.district},
      zones
    );
    assert.ok(matched, `settlement ${place.properties.name} (${place.properties.district}) should match`);
  }

  const belgatoyShali = findCatalogZoneForMapTarget(
    {kind: 'settlement', name: 'Белгатой', district: 'Шалинский район'},
    zones
  );
  const belgatoyVedeno = findCatalogZoneForMapTarget(
    {kind: 'settlement', name: 'Белгатой', district: 'Веденский район'},
    zones
  );
  assert.notEqual(belgatoyShali.key, belgatoyVedeno.key);
  assert.match(belgatoyShali.name, /Шалинский/);
  assert.match(belgatoyVedeno.name, /Веденский/);

  const popova = findCatalogZoneForMapTarget(
    {kind: 'street', bareName: 'Попова', districtId: 'akhmatovsky', roadKind: 'street'},
    zones
  );
  assert.equal(popova?.key, 'demo-street-popova');
  const otherPopova = findCatalogZoneForMapTarget(
    {kind: 'street', bareName: 'Попова', districtId: 'visaitovsky', roadKind: 'street'},
    zones
  );
  assert.equal(otherPopova?.mapId, 'visaitovsky');
  assert.notEqual(otherPopova.key, popova.key);
  assert.equal(
    findCatalogZoneForMapTarget(
      {kind: 'street', bareName: 'Попова', districtId: 'baysangurovsky', roadKind: 'street'},
      zones
    ),
    null
  );
});

test('zoneApi notifies subscribers in sync when subscribing or unsubscribing from the map', async () => {
  const api = createZoneApi({demo: true, initData: () => ''});
  const snapshots = [];
  const off = api.onChange(snapshot => snapshots.push(snapshot.subscriptions.map(item => item.key)));

  const {zones} = await api.load();
  const vedeno = findCatalogZoneForMapTarget({kind: 'district', id: 'веденский', name: 'Веденский район'}, zones);
  assert.ok(vedeno);

  await api.subscribe(vedeno.key);
  assert.deepEqual(api.getCached().subscriptions.map(item => item.key), [vedeno.key]);
  assert.equal(api.getCached().subscriptions[0].districtMode, 'all');
  assert.deepEqual(snapshots.at(-1), [vedeno.key]);

  await api.setDistrictMode(vedeno.key, 'full');
  assert.equal(api.getCached().subscriptions[0].districtMode, 'full');

  await api.setDistrictMode(vedeno.key, 'all');
  assert.equal(api.getCached().subscriptions[0].districtMode, 'all');

  await api.unsubscribe(vedeno.key);
  assert.deepEqual(api.getCached().subscriptions, []);
  assert.deepEqual(snapshots.at(-1), []);

  off();
});

test('buildZoneTree organizes all 17 territories, 5 Grozny districts, 417 settlements, and streets', async () => {
  const api = createZoneApi({demo: true, initData: () => ''});
  const {zones} = await api.load();
  const tree = buildZoneTree(zones);

  assert.equal(tree.territories.length, 17);
  assert.equal(tree.territories[0].id, 'грозный');
  assert.equal(tree.territories[0].cityDistricts.length, 5);
  assert.equal(tree.territories[0].primaryZone?.name, 'Грозный');
  assert.equal(tree.territories[0].settlements.length, 32);
  assert.equal(tree.territories[0].streetCount, 1029);
  assert.ok(tree.cityDistrictsById.get('akhmatovsky').streets.some(item => item.key === 'demo-street-popova'));

  assert.equal(tree.territories[1].id, 'аргун');
  assert.equal(tree.territories[1].primaryZone?.name, 'Аргун');
  assert.equal(tree.territories[1].settlements.length, 3);

  const totalSettlementsInTree = tree.territories.reduce(
    (sum, node) => sum + node.settlements.length + (node.primaryZone?.kind === 'settlement' ? 1 : 0),
    0
  );
  assert.equal(totalSettlementsInTree, settlements.features.length);
  assert.equal(tree.otherZones.some(item => item.key === 'demo-alkhan-churt'), true);

  const loaded = await api.load({useCache: true});
  assert.ok(Array.isArray(loaded.popular) && loaded.popular.length >= 3);
  const zoneKeys = new Set(loaded.zones.map(item => item.key));
  for (const pop of loaded.popular) assert.ok(zoneKeys.has(pop.key), pop.key);

  const stats30 = await api.loadOutageStats('30');
  assert.equal(stats30.period, '30d');
  assert.ok(stats30.districts.length >= 3);
  assert.ok(stats30.streets.length >= 1);
});
