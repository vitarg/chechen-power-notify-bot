import assert from 'node:assert/strict';
import test from 'node:test';
import {loadSchedule} from '../src/schedule.js';
import {createZoneApi} from '../src/zone-api.js';

for (const base of ['https://net-sveta.ru/', 'http://127.0.0.1:8080/miniapp/']) {
  test(`requests stay under ${base} without launch parameters`, async t => {
    const original = globalThis.document;
    globalThis.document = {baseURI: base + '?startapp=map#tgWebAppData=test'};
    t.after(() => {
      if (original === undefined) delete globalThis.document;
      else globalThis.document = original;
    });
    const requests = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
      requests.push([options.method || 'GET', url.href, options.headers.Authorization]);
      return Response.json({date: '2026-12-14', outages: [], zones: [], subscriptions: [], settings: {}});
    });
    const api = createZoneApi({demo: false, initData: () => 'test'});
    await loadSchedule('2026-12-14', {});
    await api.load();
    await api.loadSettings();
    await api.updateSettings({remindersEnabled: true});
    await api.loadOutageStats();
    assert.deepEqual(requests, [
      ['GET', base + 'api/outages?date=2026-12-14', undefined],
      ['GET', base + 'api/zones', 'tma test'],
      ['GET', base + 'api/settings', 'tma test'],
      ['PATCH', base + 'api/settings', 'tma test'],
      ['GET', base + 'api/stats?days=30', undefined]
    ]);
  });
}
