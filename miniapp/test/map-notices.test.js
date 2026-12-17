import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

// main.js pulls in CSS, so Node cannot import it; take the inlined helpers straight from the source.
const mainSource = readFileSync(new URL('../src/main.js', import.meta.url), 'utf8');
function loadHelper(name) {
  const match = mainSource.match(new RegExp(`function ${name}\\([^)]*\\) \\{[\\s\\S]*?\\n\\}`));
  assert.ok(match, `${name} not found in main.js`);
  return new Function(`${match[0]}; return ${name};`)();
}
const noticeSelection = loadHelper('noticeSelection');
const mapStreets = loadHelper('mapStreets');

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
