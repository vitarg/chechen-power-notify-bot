import assert from 'node:assert/strict';
import test from 'node:test';
import {noticeShare, shareNotice} from '../src/share.js';

test('Telegram receives a public card link and an editable overnight notice with the bot source', async () => {
  const item = {
    id: '472-0123456789abcdef', title: 'Грозный: ул. Мира & пр. Победы',
    restrictions: 'кроме д. 5', startDate: '2026-12-31', endDate: '2027-01-01',
    startsAt: '23:30', endsAt: '02:00'
  };
  let link;
  await shareNotice(noticeShare(item, '2027-01-01'), {
    isVersionAtLeast: () => true,
    openTelegramLink: value => { link = new URL(value); }
  });
  assert.equal(link.origin + link.pathname, 'https://t.me/share/url');
  assert.equal(link.searchParams.get('url'), 'https://net-sveta.ru/?date=2027-01-01&notice=456789abcdef');
  assert.equal(link.searchParams.get('text'),
    'Плановое отключение света\n31 декабря 2026 23:30 – 1 января 2027 02:00 МСК\n' +
    'Грозный: ул. Мира & пр. Победы · кроме д. 5\n\nУведомления: https://t.me/chechen_energy_notify_bot?start=share');
});

test('long street lists leave room for both links and preserve estimated duration', () => {
  const item = {
    id: 'legacy', title: 'Аргун: ' + 'ул. Мира, '.repeat(100),
    startsAt: '08:00', endsAt: null, durationText: '1,5–2 часа'
  };
  const {text, url} = noticeShare(item, '2026-12-18');
  assert.match(text, /18 декабря 2026 · с 08:00, ориентировочно на 1,5–2 часа МСК\nАргун: ул. Мира/);
  assert.ok(text.endsWith('…\n\nУведомления: https://t.me/chechen_energy_notify_bot?start=share'));
  assert.ok(text.length < 400);
  assert.equal(url, 'https://net-sveta.ru/?date=2026-12-18');
});
