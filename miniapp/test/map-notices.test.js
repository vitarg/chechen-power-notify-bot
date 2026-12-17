import assert from 'node:assert/strict';
import test from 'node:test';
import {LngLatBounds} from 'maplibre-gl';
import {extendNoticeBounds, mapStreets, noticeSelection} from '../src/map-notices.js';
import {noticePlaces} from '../src/notice-places.js';
import settlements from '../src/geo/settlements.json' with {type: 'json'};

const exact = {properties: {estimated: false}};
const estimate = {properties: {estimated: true}};
const first = {id: 'a', streets: [{feature: exact}, {feature: null}]};
const second = {id: 'b', streets: [{feature: estimate}]};
const notices = [first, second, {id: 'c'}];

test('the first card is visible without selecting it on load, date change or refresh', () => {
  const overview = {index: 0, selectedId: undefined};
  assert.deepEqual(noticeSelection(notices), overview);
  assert.deepEqual(noticeSelection(notices, overview.selectedId), overview);
  assert.deepEqual(noticeSelection(notices, first.id), {index: 0, selectedId: 'a'});
});

test('refresh follows the selected ID through reordering and clears a missing selection', () => {
  assert.deepEqual(noticeSelection([second, first], first.id), {index: 1, selectedId: 'a'});
  assert.deepEqual(noticeSelection([second], first.id), {index: 0, selectedId: undefined});
  assert.deepEqual(noticeSelection([], second.id), {index: 0, selectedId: undefined});
});

test('the map and legend use all mapped streets until a notice is chosen', () => {
  assert.deepEqual(mapStreets(notices), [exact, estimate]);
  assert.deepEqual(mapStreets(notices, second), [estimate]);
  assert.deepEqual(mapStreets(notices, notices[2]), []);
  assert.deepEqual(mapStreets([]), []);
});

test('day titles keep district context separate and deduplicate shared places', () => {
  const titles = ['Наурский район: Калиновская', 'Веденский район: Кезеной', 'ст. Калиновская'];
  const places = noticePlaces(titles.join('\n'), settlements.features);
  assert.deepEqual(places.map(place => place.properties.name), ['Калиновская', 'Кезеной']);
});

test('overview bounds include district and street extents as well as outlying places', () => {
  const district = {geometry: {type: 'Polygon'}, bbox: [45, 43, 45.5, 43.5]};
  const street = {geometry: {type: 'MultiLineString'}, bbox: [45.4, 42.9, 45.8, 43.2]};
  const place = {geometry: {type: 'Point', coordinates: [45.1, 43.8]}};
  const bounds = extendNoticeBounds(new LngLatBounds(), [district, street, place]);
  assert.deepEqual(bounds.toArray(), [[45, 42.9], [45.8, 43.8]]);
  assert.ok(extendNoticeBounds(new LngLatBounds(), []).isEmpty());
});
