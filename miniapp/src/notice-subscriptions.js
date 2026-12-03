export function installNoticeSubscriptions(root, api, authenticated, onSaving) {
  let zones = [];
  let catalog = api.getCached?.() ?? undefined;
  let loading;
  let loadError = false;
  let savingKey;
  const messages = new Map();
  const group = document.createElement('details');
  const summary = document.createElement('summary');
  group.append(summary);
  let noticeId;

  api.onChange?.(next => {
    catalog = next;
    loadError = false;
    draw();
  });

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
      if (!catalog.subscriptions.some(item => item.key === result.subscription.key)) {
        catalog = {...catalog, subscriptions: [...catalog.subscriptions, result.subscription]};
      }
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
    const eligible = zones.filter(zone => !catalog || catalog.zones.some(item => item.key === zone.key) ||
      catalog.subscriptions.some(item => item.key === zone.key));
    const target = eligible.length > 1 ? group : root;
    if (target === group) {
      const allSaved = eligible.every(zone => catalog?.subscriptions.some(item => item.key === zone.key));
      summary.textContent = allSaved ? 'Уведомления включены для всех зон' : 'Подписаться на зону';
      if (group.parentNode !== root) root.replaceChildren(group);
      while (summary.nextSibling) summary.nextSibling.remove();
    } else root.replaceChildren();
    root.hidden = !eligible.length;
    for (const zone of eligible) {
      const saved = catalog?.subscriptions.find(item => item.key === zone.key);
      if (saved || savingKey === zone.key) {
        const status = document.createElement('p');
        status.className = 'notice-subscribed';
        status.tabIndex = -1;
        status.dataset.zoneKey = zone.key;
        const savedLabel = saved?.districtMode === 'full'
          ? '✓ Уведомления включены (только весь район)'
          : '✓ Уведомления включены';
        status.textContent = (eligible.length > 1 ? zone.name + '\n' : '') +
          (saved ? savedLabel : 'Сохраняем…');
        target.append(status);
        if (focusedKey === zone.key) status.focus({preventScroll: true});
      } else {
        const button = document.createElement('button');
        button.type = 'button';
        if (!loadError) button.className = 'subscribe-zone';
        button.disabled = Boolean(savingKey || loading);
        button.dataset.zoneKey = zone.key;
        if (!loadError && target === root) {
          const label = document.createElement('span');
          const suffix = document.createElement('span');
          suffix.className = 'subscription-zone-name';
          suffix.textContent = ' · ' + zone.name;
          label.append('Подписаться', suffix);
          button.append(label);
        } else button.textContent = (loadError ? 'Проверить подписку · ' : '') + zone.name;
        button.setAttribute('aria-label', (loadError ? 'Проверить подписку на ' : 'Подписаться на ') + zone.name);
        button.addEventListener('click', () => subscribe(zone));
        target.append(button);
        if (focusedKey === zone.key) button.focus({preventScroll: true});
      }
      const message = messages.get(zone.key) || (loadError && 'Не удалось загрузить подписки.');
      if (message) {
        const note = document.createElement('small');
        note.textContent = message;
        target.append(note);
      }
    }
  }

  return {
    show(notice, reload = false) {
      if (notice?.id !== noticeId) group.open = false;
      noticeId = notice?.id;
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
