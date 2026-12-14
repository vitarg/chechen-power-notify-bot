import assert from 'node:assert/strict';
import test from 'node:test';
import {findCatalogZoneForMapTarget} from '../src/map-zone-lookup.js';
import {readNoticeStreets} from '../src/notice-streets.js';
import {searchZones} from '../src/zone-search.js';

test('a restricted street never uses whole-road geometry', () => {
  const geometry = {type: 'MultiLineString', coordinates: [
    [[45.6, 43.3], [45.7, 43.4]], [[45.65, 43.2], [45.8, 43.25]]
  ]};
  const base = {kind: 'street', districtId: 'akhmatovsky', restricted: false};
  const rows = readNoticeStreets([
    {...base, name: 'Фасадная'},
    {...base, name: 'Мира', geometry},
    {...base, name: 'Автоматчиков', restricted: true, detail: 'дом 14', geometry},
    {...base, name: 'Садовая', geometry: {...geometry, coordinates: [[[45, 43], [null, 44]]]}}
  ]);
  assert.deepEqual(rows.map(row => row.feature?.properties.name ?? null), [null, 'ул. Мира', null, null]);
  assert.deepEqual(rows[1].feature.bbox, [45.6, 43.2, 45.8, 43.4]);
  assert.match(rows[0].description, /Ахматовский район/);
  assert.match(rows[2].description, /дом 14/);
  assert.deepEqual(readNoticeStreets(undefined), []);
});

test('uses only the verified section and keeps the original label for a renamed street', () => {
  const sectionGeometry = {type: 'MultiLineString', coordinates: [[[45.6, 43.3], [45.7, 43.4]]]};
  const base = {name: 'Нефтяная', kind: 'street', restricted: true, detail: 'между 6 и 8 линиями'};
  const [section, missing, invalid, renamed] = readNoticeStreets([
    {...base, sectionGeometry},
    {...base, geometry: sectionGeometry},
    {...base, sectionGeometry: {type: 'MultiLineString', coordinates: []}},
    {name: '11 линия', kind: 'street', restricted: false, geometry: sectionGeometry, catalogName: 'кочумарова'},
  ]);
  assert.deepEqual(section.feature.geometry, sectionGeometry);
  assert.equal(section.description, base.detail);
  assert.equal(missing.feature, null);
  assert.equal(invalid.feature, null);
  assert.equal(renamed.label, 'ул. 11 линия');
  assert.equal(renamed.feature.properties.bareName, 'кочумарова');
  const zone = {
    name: 'улица Кочумарова · Висаитовский р-н', kind: 'street', mapId: 'visaitovsky',
    aliases: ['кочумарова', '11 линия', '11-я линия'],
  };
  const target = {kind: 'street', ...renamed.feature.properties};
  assert.equal(findCatalogZoneForMapTarget(target, [zone]), zone);
  assert.deepEqual(searchZones([zone], renamed.label).items, [zone]);
  assert.deepEqual(searchZones([zone], '11-я линия').items, [zone]);
});
