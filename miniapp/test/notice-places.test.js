import assert from 'node:assert/strict';
import test from 'node:test';
import {noticePlaces} from '../src/notice-places.js';
import settlements from '../src/geo/settlements.json' with {type: 'json'};

function place(name, district, aliases) {
  return {type: 'Feature', properties: {name, district, aliases, kind: 'village'},
    geometry: {type: 'Point', coordinates: [45, 43]}};
}

test('the regional register has distinct mapped points for all 373 settlements', () => {
  const registered = settlements.features.filter(f => f.properties.registeredType);
  const byType = {};
  const identifiers = new Set();
  for (const {properties, geometry} of registered) {
    const {registeredName, name, district, registeredType} = properties;
    identifiers.add(JSON.stringify([district, registeredName ?? name]));
    byType[registeredType] = (byType[registeredType] ?? 0) + 1;
    assert.equal(geometry.type, 'Point');
    assert.equal(geometry.coordinates.length, 2);
    assert.ok(geometry.coordinates.every(Number.isFinite));
  }
  assert.equal(identifiers.size, 373);
  assert.deepEqual(byType, {город: 11, село: 309, станица: 19, поселок: 17, хутор: 17});
  for (const [district, name] of [['Наурский', 'Суворовский'], ['Веденский', 'Кезеной']]) {
    assert.deepEqual(noticePlaces(`${district} район: ${name}`, registered).map(f => f.properties.name), [name]);
  }
});

test('the three 30 November notices identify whole names in source order, including the partially affected city', () => {
  const first = ['Гордали', 'Курчали', 'Верхние Курчали', 'Нижние Курчали', 'Средние Курчали',
    'Бас-Гордали', 'Хашки-Мохк', 'Центарой', 'Белгатой', 'Дарго', 'Тазен-Кала'];
  const second = ['Гребенская', 'Воскресеновское', 'Шелковская'];
  const third = ['Савельевская', 'Калиновская'];
  const features = settlements.features;
  const rows = [
    ['Ножай-Юртовский и Веденский районы: с.Гордали, с.Курчали, с.Верхние Курчали, с.Нижние Курчали, с.Средние Курчали, с.Бас-Гордали, с.Хашки-Мохк, с.Центорой, с.Белгатой, с.Дарго, с.Тазен-Кала', first],
    ['Шелковской район: ст.Гребенская, с.Воскресеновское, частично г.Шелковская', second],
    ['Наурский район: ст.Савельевская, ст.Калиновская', third],
  ];
  for (const [title, expected] of rows) {
    assert.deepEqual(noticePlaces(title, features).map(f => f.properties.name), expected);
  }
});

test('shared prefixes, aliases and duplicate mentions resolve to one feature; ambiguous or conflicting districts do not', () => {
  const north = place('Белгатой', 'Веденский муниципальный район');
  const south = place('Белгатой', 'Шалинский район');
  const other = place('Тазен-Кала', 'Веденский район', ['Тазенкала']);
  const features = [south, north, other];
  assert.deepEqual(noticePlaces('с.Белгатой', features), []);
  assert.deepEqual(noticePlaces('Наурский район: с.Белгатой', features), []);
  assert.deepEqual(noticePlaces('Веденский и Шалинский районы: с.Белгатой', features), []);
  assert.deepEqual(noticePlaces('Веденский район: села Белгатой и Тазенкала, с.Тазен‑Кала', features), [north, other]);
  assert.deepEqual(noticePlaces('Шалинский район: с.Белгатой; Веденский район: с.Белгатой', features), [south, north]);
});

test('districts, exclusions, street lists and substring matches cannot masquerade as additional settlements', () => {
  const a = place('Шали'), b = place('Мира'), c = place('Гордали');
  const features = [a, b, c];
  assert.deepEqual(noticePlaces('Шалинский район', features), []);
  assert.deepEqual(noticePlaces('с.Бас-Гордали, ул.Шали и Мира', features), []);
  assert.deepEqual(noticePlaces('г.Шали: ул.Гордали, Мира', features), [a]);
  assert.deepEqual(noticePlaces('г.Шали, за исключением с.Гордали и с.Мира', features), [a]);
  assert.deepEqual(noticePlaces('поворот на с.Гордали', features), []);
});
