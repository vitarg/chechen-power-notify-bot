import assert from 'node:assert/strict';
import {stat} from 'node:fs/promises';
import test from 'node:test';
import {createPropertyExpression, featureFilter, latest} from '@maplibre/maplibre-gl-style-spec';
import basemap from '../src/geo/basemap.json' with {type: 'json'};
import districts from '../src/geo/districts.json' with {type: 'json'};
import {createMapStyle, installStreetDetail, visibleSettlements} from '../src/map-style.js';
import municipalities from '../src/geo/municipal-districts.json' with {type: 'json'};
import {loadSchedule} from '../src/schedule.js';

test('regional notices use municipal boundaries and only full districts can be filled', async () => {
  const ids = new Set(municipalities.features.map(feature => feature.id));
  assert.equal(ids.size, municipalities.features.length);
  for (const id of ['грозненский', 'веденский', 'наурский', 'шелковской']) assert.ok(ids.has(id), id);
  for (const feature of municipalities.features) {
    assert.equal(feature.id, feature.properties.id);
    const [west, south, east, north] = feature.bbox;
    const [lon, lat] = feature.properties.labelPoint;
    assert.ok(lon >= west && lon <= east && lat >= south && lat <= north, feature.id);
  }
  const {outages} = await loadSchedule('2026-11-30', {today: '2026-11-30', demo: true});
  const mappedIds = new Set([...ids, ...districts.features.map(feature => feature.id)]);
  for (const row of outages) for (const id of row.districtIds) assert.ok(mappedIds.has(id), id);
  const layers = createMapStyle('dark', '/miniapp/').layers;
  assert.equal(layers.find(layer => layer.id === 'municipal-boundaries').source, 'municipalities');
  assert.deepEqual(layers.find(layer => layer.id === 'district-notice-fill').filter, ['==', ['get', 'full'], true]);
  assert.deepEqual(layers.find(layer => layer.id === 'district-notice-hatch').filter, ['==', ['get', 'partial'], true]);
});

test('Chechen cities have named point labels throughout the regional and city views', () => {
  const style = createMapStyle('light', '/miniapp/');
  const layer = style.layers.find(item => item.id === 'town-names');
  assert.equal(layer.type, 'symbol');
  assert.ok((layer.minzoom ?? 0) <= basemap.regionMinZoom && (layer.maxzoom ?? 24) > basemap.tileZoom);
  const points = style.sources[layer.source].data.features;
  const names = new Set(points.map(item => item.properties.name));
  assert.equal(names.size, points.length);
  for (const name of ['Грозный', 'Аргун', 'Шали', 'Гудермес', 'Урус-Мартан']) {
    assert.ok(points.some(p => p.properties.name === name && p.geometry.type === 'Point'), name);
  }
});

test('ordinary settlement labels and dots are progressively revealed with zoom', () => {
  const {filter} = featureFilter(visibleSettlements, 'layers[settlements].filter');
  const visible = (zoom, properties) => filter({zoom}, {type: 1, properties});
  assert.equal(visible(10.99, {kind: 'village', registeredType: 'село'}), false);
  assert.equal(visible(11, {kind: 'hamlet', registeredType: 'село'}), true);
  assert.equal(visible(11, {kind: 'village', registeredType: 'станица'}), true);
  assert.equal(visible(11, {kind: 'village'}), true);
  assert.equal(visible(12.99, {kind: 'village', registeredType: 'хутор'}), false);
  assert.equal(visible(12.99, {kind: 'suburb'}), false);
  assert.equal(visible(13, {kind: 'hamlet', registeredType: 'хутор'}), true);

  const style = createMapStyle('light', '/miniapp/');
  const townFilter = featureFilter(style.layers.find(layer => layer.id === 'town-names').filter, 'layers[town-names].filter');
  const towns = style.sources.towns.data.features;
  for (const [name, zoom, expected] of [['Шатой', 8, true], ['Толстой-Юрт', 8, true], ['Гойты', 10, false], ['Гойты', 11, true]]) {
    const {properties} = towns.find(town => town.properties.name === name);
    assert.equal(townFilter.filter({zoom}, {type: 1, properties}), expected, name);
  }
});

test('a possible section is only drawn by the dashed layer in both themes', () => {
  for (const theme of ['dark', 'light']) {
    const layers = createMapStyle(theme, '/miniapp/').layers
      .filter(layer => layer.source === 'notice-streets' && layer.type === 'line');
    const visible = estimated => layers.filter(layer =>
      featureFilter(layer.filter, layer.id).filter({zoom: 14}, {type: 2, properties: {estimated}}));
    const dashed = visible(true);
    assert.equal(dashed.length, 1);
    assert.deepEqual(dashed[0].paint['line-dasharray'], [2, 1.5]);
    assert.deepEqual(visible(false).map(l => l.id), ['notice-street-casing', 'notice-street-lines']);
  }
});

test('street detail adds residential street and alley names as the map zooms in', () => {
  const layers = [];
  installStreetDetail({
    getZoom: () => 14,
    on() {}, off() {}, addSource() {},
    addLayer(layer) { layers.push(layer); },
  });
  const buildings = layers.find(layer => layer.id === 'buildings');
  const streets = layers.find(layer => layer.id === 'detail-street-names');
  assert.equal(streets.source, buildings.source);
  assert.equal(streets['source-layer'], 'transportation_name');
  assert.equal(streets.minzoom, 14);
  const {filter} = featureFilter(streets.filter, 'layers[detail-street-names].filter');
  const visible = (zoom, properties) => filter({zoom}, {type: 2, properties});
  assert.equal(visible(14, {class: 'minor', 'name:ru': 'улица Грибоедова'}), true);
  assert.equal(visible(14, {class: 'minor'}), false);
  assert.equal(visible(15, {class: 'service', name: 'Рубежный переулок'}), false);
  assert.equal(visible(16, {class: 'service', name: 'Рубежный переулок'}), true);

  const expression = createPropertyExpression(streets.layout['text-field'], 'text-field', latest.layout_symbol['text-field']);
  assert.equal(expression.result, 'success');
  const caption = (zoom, name) => expression.value.evaluate({zoom}, {type: 2, properties: {name}}).toString();
  assert.equal(caption(15, 'улица Грибоедова'), 'улица Грибоедова');
  assert.equal(caption(16, 'улица Грибоедова'), 'ул. Грибоедова');
  assert.equal(caption(16, 'Больничный переулок'), 'Больничный пер.');
  assert.equal(caption(17, '1-й переулок Бородина'), '1-й пер. Бородина');
  assert.equal(caption(18, 'бульвар Эсамбаева'), 'бульвар Эсамбаева');
});

async function checkTileCoverage(zoom, bounds) {
  const count = 2 ** zoom;
  const column = lon => Math.floor((lon + 180) / 360 * count);
  const row = lat => Math.floor((1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2 * count);
  const [west, south, east, north] = bounds;
  for (let x = column(west); x <= column(east); x++) {
    for (let y = row(north); y <= row(south); y++) {
      const path = basemap.tilePath.replace('{z}', zoom).replace('{x}', x).replace('{y}', y);
      assert.ok((await stat(new URL('../public/' + path, import.meta.url))).size > 0, path);
    }
  }
}

test('the offline map contains the city and both regional zoom levels', async () => {
  await checkTileCoverage(basemap.tileZoom, basemap.bounds);
  for (let zoom = basemap.regionMinZoom; zoom <= basemap.regionTileZoom; zoom++) {
    await checkTileCoverage(zoom, basemap.regionTileBounds);
  }
});

test('all selectable districts have a matching map ID, geographic bounds and closed rings', () => {
  const ids = new Set();
  for (const {id, properties, bbox, geometry} of districts.features) {
    assert.equal(id, properties.id);
    assert.ok(!ids.has(id), id);
    ids.add(id);
    assert.match(properties.source, /^https:\/\/www\.openstreetmap\.org\/relation\/\d+$/);
    const [west, south, east, north] = bbox;
    assert.ok(west < east && south < north, id);
    const polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.coordinates;
    for (const rings of polygons) {
      for (const ring of rings) {
        assert.ok(ring.length >= 4, id);
        assert.deepEqual(ring[0], ring.at(-1), id);
        for (const [lon, lat] of ring) assert.ok(lon >= west && lon <= east && lat >= south && lat <= north, id);
      }
    }
  }
  assert.deepEqual(ids, new Set(['akhmatovsky', 'baysangurovsky', 'putinsky', 'visaitovsky', 'sheikh-mansurovsky']));
});
