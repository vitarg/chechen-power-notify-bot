import assert from 'node:assert/strict';
import test from 'node:test';
import {mapStreets, noticeSelection} from '../src/map-notices.js';

const exact = {properties: {estimated: false}};
const estimate = {properties: {estimated: true}};
const first = {id: 'a', streets: [{feature: exact}, {feature: null}]};
const second = {id: 'b', streets: [{feature: estimate}]};
const notices = [first, second, {id: 'c'}];

test('refresh follows the selected ID through reordering and clears a missing selection', () => {
  assert.deepEqual(noticeSelection([second, first], first.id), {index: 1, selectedId: 'a'});
  assert.deepEqual(noticeSelection([second], first.id), {index: 0, selectedId: undefined});
  assert.deepEqual(noticeSelection([], second.id), {index: 0, selectedId: undefined});
  assert.deepEqual(noticeSelection(notices), {index: 0, selectedId: undefined});
});

test('the map and legend use all mapped streets until a notice is chosen', () => {
  assert.deepEqual(mapStreets(notices), [exact, estimate]);
  assert.deepEqual(mapStreets(notices, second), [estimate]);
  assert.deepEqual(mapStreets(notices, notices[2]), []);
  assert.deepEqual(mapStreets([]), []);
});
