import assert from 'node:assert/strict';
import test from 'node:test';
import {addDays, calendarPage, formatCheckTime, outageTime, todayInGrozny} from '../src/dates.js';
import {loadSchedule} from '../src/schedule.js';

test('the selected date rolls over at midnight in Grozny', () => {
  assert.equal(todayInGrozny(new Date('2026-11-30T20:59:59Z')), '2026-11-30');
  assert.equal(todayInGrozny(new Date('2026-11-30T21:00:00Z')), '2026-12-01');
  assert.equal(addDays('2026-12-31', 1), '2027-01-01');
  assert.match(formatCheckTime('2026-11-30T21:05:00Z'), /1 декабря.*00:05 мск/);
});

test('the date picker starts on Monday and supports leap years and year boundaries', () => {
  const december = calendarPage('2026-11', 1);
  assert.equal(december.leading, 1);
  assert.equal(calendarPage(december.month, 1).month, '2027-01');
  assert.equal(calendarPage('2028-02').days, 29);
});

test('the demo distinguishes a city district, individual localities and a whole municipal district', async () => {
  const options = {today: '2026-11-30', demo: true};
  const first = await loadSchedule('2026-11-30', options);
  assert.equal(first.outages[0].zoneId, 'sheikh-mansurovsky');
  assert.deepEqual(first.outages[1].districtIds, ['наурский']);
  assert.deepEqual(first.outages[1].fullDistrictIds, []);
  assert.deepEqual(first.outages[2].districtIds, first.outages[2].fullDistrictIds);
  assert.deepEqual((await loadSchedule('2026-12-01', options)).outages, []);
});

test('a failed live response never becomes an empty schedule or a demo outage', async t => {
  t.mock.method(globalThis, 'fetch', async url => {
    assert.equal(url.href, 'https://example.org/miniapp/api/outages?date=2026-11-30');
    return new Response(null, {status: 503});
  });
  const original = globalThis.document;
  globalThis.document = {baseURI: 'https://example.org/miniapp/'};
  try {
    await assert.rejects(loadSchedule('2026-11-30', {demo: false}), /503/);
  } finally {
    if (original) globalThis.document = original;
    else delete globalThis.document;
  }
});

test('a damaged schedule preserves usable notices and never reports a false empty day', async t => {
  const date = '2026-11-30';
  const notice = {id: 'one', title: 'Наурский район'};
  const payload = {date, availableThrough: '2026-11-31', outages: [null, notice]};
  globalThis.document = {baseURI: 'https://example.org/miniapp/'};
  t.after(() => { delete globalThis.document; });
  t.mock.method(globalThis, 'fetch', async () => Response.json(payload));

  const partial = await loadSchedule(date, {});
  assert.deepEqual(partial.outages, [notice]);
  assert.equal(partial.complete, false);
  assert.equal(partial.availableThrough, undefined);

  payload.outages = [null];
  await assert.rejects(loadSchedule(date, {}), /Incomplete schedule/);
  payload.outages = [];
  assert.equal((await loadSchedule(date, {})).complete, true);
});

test('an estimated duration is a complete notice and never implies an exact end', async t => {
  const date = '2026-12-02';
  const notice = {id: '10205', title: 'Ачхой-Мартан', startsAt: '15:30', endsAt: null, durationText: '1,5–2 часа'};
  globalThis.document = {baseURI: 'https://example.org/miniapp/'};
  t.after(() => { delete globalThis.document; });
  t.mock.method(globalThis, 'fetch', async () => Response.json({date, outages: [notice]}));
  assert.equal((await loadSchedule(date, {})).complete, true);
  assert.deepEqual(outageTime(notice.startsAt, notice.endsAt, notice.durationText, ' — '), {
    interval: 'с 15:30', duration: 'ориентировочно на 1,5–2 часа', label: 'с 15:30, ориентировочно на 1,5–2 часа'
  });
  assert.equal(outageTime('15:30', null, ' '), null);
  assert.equal(outageTime('25:30', null, notice.durationText), null);
  assert.deepEqual(outageTime('09:00:00', '16:00:00'), {
    interval: '09:00–16:00', duration: '7 часов', label: '09:00–16:00'
  });
});
