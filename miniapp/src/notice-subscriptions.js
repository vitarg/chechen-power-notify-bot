export function installNoticeSubscriptions(root, api, authenticated, onSaving) {
  let zones = [];
  let catalog;
  let loading;
  let loadError = false;
  let savingKey;
  const messages = new Map();

  function refresh() {
    catalog = undefined;
    loadError = false;
    messages.clear();
    const current = api.load();
    loading = current;
    draw();
    current.then(data => {
      if (loading === current) catalog = data;
    }).catch(() => {
      if (loading === current) loadError = true;
    }).finally(() => {
      if (loading !== current) return;
      loading = undefined;
      draw();
    });
  }

  async function subscribe(zone) {
    if (savingKey) return;
    if (!authenticated()) {
      messages.set(zone.key, 'Для подписки откройте карту из чата с ботом в Telegram.');
      draw();
      return;
    }
    if (!catalog) return refresh();
    savingKey = zone.key;
    messages.delete(zone.key);
    onSaving(true);
    draw();
    try {
      const result = await api.subscribe(zone.key);
      catalog.subscriptions = [...catalog.subscriptions, result.subscription];
      if (result.backfillPending) messages.set(zone.key, 'Прошлые объявления не удалось отправить в чат.');
    } catch (error) {
      if (error.status === 409 || error.status === 404) refresh();
      else messages.set(zone.key, error.status === 401
        ? 'Для подписки заново откройте карту из чата с ботом.'
        : 'Не удалось подтвердить подписку. Попробуйте ещё раз.');
    } finally {
      savingKey = undefined;
      onSaving(false);
      draw();
    }
  }

  function draw() {
    const focusedKey = root.contains(document.activeElement) ? document.activeElement.dataset.zoneKey : null;
    root.replaceChildren();
    const eligible = zones.filter(zone => !catalog || catalog.zones.some(item => item.key === zone.key) ||
      catalog.subscriptions.some(item => item.key === zone.key));
    root.hidden = !eligible.length;
    for (const zone of eligible) {
      const saved = catalog?.subscriptions.some(item => item.key === zone.key);
      if (saved || savingKey === zone.key) {
        const status = document.createElement('p');
        status.className = 'notice-subscribed';
        status.tabIndex = -1;
        status.dataset.zoneKey = zone.key;
        status.textContent = (eligible.length > 1 ? zone.name + '\n' : '') +
          (saved ? '✓ Уведомления включены' : 'Сохраняем…');
        root.append(status);
        if (focusedKey === zone.key) status.focus({preventScroll: true});
      } else {
        const button = document.createElement('button');
        button.type = 'button';
        button.disabled = Boolean(savingKey || loading);
        button.dataset.zoneKey = zone.key;
        button.textContent = loadError ? 'Проверить подписку\n' + zone.name : 'Подписаться на\n' + zone.name;
        button.addEventListener('click', () => subscribe(zone));
        root.append(button);
        if (focusedKey === zone.key) button.focus({preventScroll: true});
      }
      const message = messages.get(zone.key) || (loadError && 'Не удалось загрузить подписки.');
      if (message) {
        const note = document.createElement('small');
        note.textContent = message;
        root.append(note);
      }
    }
  }

  return {
    show(notice, reload = false) {
      zones = Array.isArray(notice?.subscriptionZones) ? notice.subscriptionZones.filter(zone =>
        typeof zone?.name === 'string' && zone.name.trim() && typeof zone.key === 'string' && zone.key.trim()) : [];
      if (reload && !savingKey) {
        catalog = undefined;
        loading = undefined;
        loadError = false;
        messages.clear();
      }
      if (zones.length && authenticated() && !catalog && !loading && !loadError) refresh();
      else draw();
    }
  };
}
