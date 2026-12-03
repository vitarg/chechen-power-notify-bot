import {Popup} from 'maplibre-gl';
import {findCatalogZoneForMapTarget} from './map-zone-lookup.js';

export function createMapPlacePopup(map, {zoneApi, authenticated, onClose} = {}) {
  let popup = null;
  let activeTarget = null;
  let catalog = zoneApi?.getCached?.() ?? null;
  let loading = false;
  let loadError = false;
  let saving = false;
  let noticeText = '';

  const unsubscribeStore = zoneApi?.onChange?.(next => {
    catalog = next;
    loadError = false;
    if (popup && activeTarget) render();
  });

  function ensureCatalog(force = false) {
    if (!zoneApi || !authenticated?.()) return;
    if (loading || (!force && catalog)) return;
    loading = true;
    loadError = false;
    render();
    zoneApi.load({useCache: !force}).then(data => {
      catalog = data;
    }).catch(() => {
      loadError = true;
    }).finally(() => {
      loading = false;
      if (popup && activeTarget) render();
    });
  }

  async function toggleSubscription(zone, subscribed) {
    if (saving || !zoneApi) return;
    saving = true;
    noticeText = '';
    render();
    try {
      if (subscribed) {
        await zoneApi.unsubscribe(zone.key);
      } else {
        const result = await zoneApi.subscribe(zone.key);
        if (result?.backfillPending) {
          noticeText = 'Подписка включена, но прошлые объявления не удалось отправить в чат.';
        }
      }
    } catch (error) {
      if (error?.status === 409 || error?.status === 404) {
        ensureCatalog(true);
      } else if (error?.status === 401) {
        noticeText = 'Заново откройте карту из чата с ботом в Telegram.';
      } else {
        noticeText = 'Не удалось сохранить изменение. Попробуйте ещё раз.';
      }
    } finally {
      saving = false;
      if (popup && activeTarget) render();
    }
  }

  function render() {
    if (!popup || !activeTarget) return;
    const root = document.createElement('div');
    root.className = 'map-place-card';

    const title = document.createElement('strong');
    title.className = 'map-place-title';
    title.textContent = activeTarget.name;
    root.append(title);

    const metaParts = [];
    if (activeTarget.subtitle) metaParts.push(activeTarget.subtitle);
    if (activeTarget.kind !== 'street') {
      metaParts.push(activeTarget.hasOutage ? 'Есть объявление на этот день' : 'Объявлений на этот день нет');
    }
    if (metaParts.length) {
      const meta = document.createElement('p');
      meta.className = 'map-place-meta';
      if (activeTarget.hasOutage) meta.classList.add('has-outage');
      meta.textContent = metaParts.join(' · ');
      root.append(meta);
    }

    if (zoneApi && authenticated?.()) {
      const zone = catalog ? findCatalogZoneForMapTarget(activeTarget, catalog.zones) : null;
      const subscribed = Boolean(zone && catalog?.subscriptions.some(item => item.key === zone.key));

      if (loading && !catalog) {
        const state = document.createElement('p');
        state.className = 'map-place-hint';
        state.textContent = 'Проверяем подписку…';
        root.append(state);
      } else if (loadError && !catalog) {
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.className = 'map-place-btn map-place-btn-secondary';
        retry.textContent = 'Проверить подписку';
        retry.addEventListener('click', () => ensureCatalog(true));
        root.append(retry);
      } else if (zone) {
        const actions = document.createElement('div');
        actions.className = 'map-place-actions';

        if (subscribed) {
          const badge = document.createElement('span');
          badge.className = 'map-place-subscribed';
          badge.textContent = '✓ Уведомления включены';
          actions.append(badge);
        }

        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = subscribed
          ? 'map-place-btn map-place-btn-secondary'
          : 'map-place-btn map-place-btn-primary';
        btn.disabled = saving;
        btn.textContent = saving ? 'Сохраняем…' : subscribed ? 'Отключить' : 'Подписаться';
        btn.addEventListener('click', () => toggleSubscription(zone, subscribed));
        actions.append(btn);
        root.append(actions);
      }
    } else if (zoneApi) {
      const hint = document.createElement('p');
      hint.className = 'map-place-hint';
      hint.textContent = 'Откройте карту из бота в Telegram, чтобы подписаться.';
      root.append(hint);
    }

    if (noticeText) {
      const note = document.createElement('p');
      note.className = 'map-place-error';
      note.textContent = noticeText;
      root.append(note);
    }

    popup.setDOMContent(root);
  }

  function close() {
    if (!popup) return;
    const current = popup;
    popup = null;
    activeTarget = null;
    noticeText = '';
    current.remove();
    onClose?.();
  }

  function open(target, lngLat) {
    if (popup) {
      const previous = popup;
      popup = null;
      previous.remove();
    }
    activeTarget = target;
    noticeText = '';
    popup = new Popup({
      closeButton: true,
      closeOnClick: false,
      offset: target.kind === 'settlement' ? 8 : 6,
      maxWidth: '280px',
      className: 'settlement-popup map-place-popup',
    })
      .setLngLat(lngLat)
      .addTo(map);
    const current = popup;
    current.on('close', () => {
      if (popup === current) {
        popup = null;
        activeTarget = null;
        noticeText = '';
        onClose?.();
      }
    });
    render();
    ensureCatalog(false);
  }

  return {
    open,
    close,
    isOpen() {
      return Boolean(popup);
    },
    destroy() {
      unsubscribeStore?.();
      close();
    },
  };
}
