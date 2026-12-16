import assert from 'node:assert/strict';
import test from 'node:test';
import {installBotPromo} from '../src/bot-promo.js';

function mount() {
  const button = new EventTarget();
  const promo = {hidden: true, querySelector: () => button};
  installBotPromo(promo);
  return {promo, close: () => button.dispatchEvent(new Event('click'))};
}

test('bot promo respects Telegram launches and browser dismissal', t => {
  const storage = new Map();
  globalThis.window = {localStorage: {getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value)}};
  globalThis.location = {hash: '#tgWebAppData=test'};
  t.after(() => {
    delete globalThis.window;
    delete globalThis.location;
  });

  assert.equal(mount().promo.hidden, true);
  location.hash = '';
  window.Telegram = {WebApp: {}};
  assert.equal(mount().promo.hidden, true);
  delete window.Telegram;

  const {promo, close} = mount();
  assert.equal(promo.hidden, false);
  close();
  assert.equal(promo.hidden, true);
  assert.equal(mount().promo.hidden, true);

  Object.defineProperty(window, 'localStorage', {get() { throw new Error('blocked'); }});
  const blocked = mount();
  assert.equal(blocked.promo.hidden, false);
  blocked.close();
  assert.equal(blocked.promo.hidden, true);
});
