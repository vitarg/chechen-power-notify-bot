import assert from 'node:assert/strict';
import test from 'node:test';
import {readNoticeStreets} from '../src/notice-streets.js';

test('only located whole-street mentions supply geometry for the selected notice', () => {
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
