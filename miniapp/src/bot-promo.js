import {isTelegramLaunch} from './telegram.js';

const storageKey = 'net-sveta-bot-promo-dismissed';

export function installBotPromo(promo) {
  if (isTelegramLaunch()) return;
  try {
    if (window.localStorage.getItem(storageKey) === '1') return;
  } catch {
    // Storage may be blocked in private browsing.
  }

  promo.hidden = false;
  promo.querySelector('button').addEventListener('click', () => {
    promo.hidden = true;
    try {
      window.localStorage.setItem(storageKey, '1');
    } catch {
      // The promo stays hidden for this page even without storage.
    }
  });
}
