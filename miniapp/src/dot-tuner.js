import './dot-tuner.css';
import {createDefaultOutageStyle, DOT_TILE_RATIO, GAP_STEPS} from './outage-dots.js';

const STORAGE_KEY = 'chechen-power-outage-tuner-v2';

const DIRECTION_CELLS = [
  {id: 'nw', label: '↖', title: 'Снизу-справа вверх-влево'},
  {id: 'n', label: '↑', title: 'Снизу вверх'},
  {id: 'ne', label: '↗', title: 'Снизу-слева вверх-вправо'},
  {id: 'w', label: '←', title: 'Справа налево'},
  {id: 'water', label: '◎', title: 'Водная гладь (2D перелив)'},
  {id: 'e', label: '→', title: 'Слева направо'},
  {id: 'sw', label: '↙', title: 'Сверху-справа вниз-влево'},
  {id: 's', label: '↓', title: 'Сверху вниз'},
  {id: 'se', label: '↘', title: 'Сверху-слева вниз-вправо'}
];

function mergeStyle(defaults, saved) {
  if (!saved || typeof saved !== 'object') return defaults;
  for (const theme of ['light', 'dark']) {
    if (!saved[theme]) continue;
    if (typeof saved[theme].labelColor === 'string') defaults[theme].labelColor = saved[theme].labelColor;
    for (const kind of ['full', 'partial']) {
      if (saved[theme][kind] && typeof saved[theme][kind] === 'object') {
        Object.assign(defaults[theme][kind], saved[theme][kind]);
      }
    }
  }
  return defaults;
}

export function loadSavedOutageStyle() {
  const defaults = createDefaultOutageStyle();
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return defaults;
    return mergeStyle(defaults, JSON.parse(raw));
  } catch {
    return defaults;
  }
}

function saveOutageStyle(style) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(style));
  } catch {
    // Ignore storage quota / private mode errors
  }
}

export function installDotTuner(mapArea, {style, getTheme, onStyleChange, onThemeToggle, onPauseChange}) {
  let activeKind = 'full';
  let paused = false;
  let open = true;

  const fab = document.createElement('button');
  fab.type = 'button';
  fab.className = 'tuner-fab';
  fab.textContent = 'Настройки стиля';
  fab.hidden = open;

  const panel = document.createElement('aside');
  panel.className = 'tuner-panel';
  panel.setAttribute('aria-label', 'Настройки стиля отключений');
  panel.hidden = !open;

  panel.innerHTML = `
    <div class="tuner-head">
      <h3 class="tuner-title">Стиль отключений</h3>
      <div class="tuner-head-actions">
        <button type="button" class="tuner-chip" data-action="theme"></button>
        <button type="button" class="tuner-chip" data-action="pause" aria-pressed="false">Пауза</button>
        <button type="button" class="tuner-close" data-action="close" aria-label="Свернуть панель">×</button>
      </div>
    </div>

    <div class="tuner-tabs" role="tablist">
      <button type="button" class="tuner-tab" role="tab" data-kind="full" aria-selected="true">Весь район</button>
      <button type="button" class="tuner-tab" role="tab" data-kind="partial" aria-selected="false">Часть района</button>
    </div>

    <div class="tuner-body">
      <section class="tuner-section">
        <p class="tuner-section-title">Точки (Халфтон)</p>

        <div class="tuner-row">
          <label for="t-gap">Расстояние между точками</label>
          <span class="tuner-val" data-readout="gap"></span>
          <input id="t-gap" type="range" min="0" max="${GAP_STEPS.length - 1}" step="1" data-field="gapIndex">
        </div>

        <div class="tuner-row">
          <label for="t-dotSize">Толщина (размер) точек</label>
          <span class="tuner-val" data-readout="dotSize"></span>
          <input id="t-dotSize" type="range" min="0.4" max="4.5" step="0.05" data-field="dotSize">
        </div>

        <div class="tuner-row">
          <label for="t-minScale">Размер во впадине</label>
          <span class="tuner-val" data-readout="minScale"></span>
          <input id="t-minScale" type="range" min="0" max="1.2" step="0.02" data-field="minScale">
        </div>

        <div class="tuner-row">
          <label for="t-waveGain">Рост на гребне</label>
          <span class="tuner-val" data-readout="waveGain"></span>
          <input id="t-waveGain" type="range" min="0" max="2.5" step="0.05" data-field="waveGain">
        </div>

        <div class="tuner-row">
          <label for="t-alphaMin">Прозрачность мин.</label>
          <span class="tuner-val" data-readout="alphaMin"></span>
          <input id="t-alphaMin" type="range" min="0" max="1" step="0.02" data-field="alphaMin">
        </div>

        <div class="tuner-row">
          <label for="t-alphaMax">Прозрачность макс.</label>
          <span class="tuner-val" data-readout="alphaMax"></span>
          <input id="t-alphaMax" type="range" min="0.05" max="1" step="0.02" data-field="alphaMax">
        </div>

        <div class="tuner-row">
          <label for="t-layerOpacity">Прозрачность всего слоя</label>
          <span class="tuner-val" data-readout="layerOpacity"></span>
          <input id="t-layerOpacity" type="range" min="0" max="1" step="0.02" data-field="layerOpacity">
        </div>

        <div class="tuner-color-row">
          <label for="t-color1">Цвет точек 1 (основной)</label>
          <span class="tuner-color-wrap">
            <input id="t-color1" type="color" data-color="color1">
            <input type="text" class="tuner-hex" data-hex="color1" maxlength="7" aria-label="Hex цвет 1">
          </span>
        </div>

        <div class="tuner-color-row">
          <label for="t-color2">Цвет точек 2 (гребень)</label>
          <span class="tuner-color-wrap">
            <input id="t-color2" type="color" data-color="color2">
            <input type="text" class="tuner-hex" data-hex="color2" maxlength="7" aria-label="Hex цвет 2">
          </span>
        </div>

        <div class="tuner-row">
          <label for="t-colorMix">Сила перелива цвета</label>
          <span class="tuner-val" data-readout="colorMix"></span>
          <input id="t-colorMix" type="range" min="0" max="1.5" step="0.05" data-field="colorMix">
        </div>
      </section>

      <section class="tuner-section">
        <p class="tuner-section-title">Волна (направление и ход)</p>

        <div class="tuner-dir-grid" data-dir-grid>
          ${DIRECTION_CELLS.map(d => `<button type="button" class="tuner-dir-btn" data-dir="${d.id}" title="${d.title}" aria-pressed="false">${d.label}</button>`).join('')}
        </div>

        <div class="tuner-row">
          <label for="t-speed">Скорость волны</label>
          <span class="tuner-val" data-readout="speed"></span>
          <input id="t-speed" type="range" min="0" max="2.5" step="0.05" data-field="speed">
        </div>

        <div class="tuner-row">
          <label for="t-freq">Частота (число волн)</label>
          <span class="tuner-val" data-readout="freq"></span>
          <input id="t-freq" type="range" min="1" max="4" step="1" data-field="freq">
        </div>

        <div class="tuner-row">
          <label for="t-warp">Водность (изгиб волны)</label>
          <span class="tuner-val" data-readout="warp"></span>
          <input id="t-warp" type="range" min="0" max="2" step="0.05" data-field="warp">
        </div>

        <div class="tuner-row">
          <label for="t-power">Контраст гребня</label>
          <span class="tuner-val" data-readout="power"></span>
          <input id="t-power" type="range" min="0.5" max="3.5" step="0.05" data-field="power">
        </div>
      </section>

      <section class="tuner-section">
        <p class="tuner-section-title">Подложка (тинт)</p>

        <div class="tuner-color-row">
          <label for="t-tintColor">Цвет подложки</label>
          <span class="tuner-color-wrap">
            <input id="t-tintColor" type="color" data-color="tintColor">
            <input type="text" class="tuner-hex" data-hex="tintColor" maxlength="7" aria-label="Hex подложки">
          </span>
        </div>

        <div class="tuner-row">
          <label for="t-tintOpacity">Прозрачность подложки</label>
          <span class="tuner-val" data-readout="tintOpacity"></span>
          <input id="t-tintOpacity" type="range" min="0" max="0.6" step="0.01" data-field="tintOpacity">
        </div>
      </section>

      <section class="tuner-section">
        <p class="tuner-section-title">Граница района (линия)</p>

        <div class="tuner-color-row">
          <label for="t-lineColor">Цвет линии</label>
          <span class="tuner-color-wrap">
            <input id="t-lineColor" type="color" data-color="lineColor">
            <input type="text" class="tuner-hex" data-hex="lineColor" maxlength="7" aria-label="Hex линии">
          </span>
        </div>

        <div class="tuner-row">
          <label for="t-lineWidth">Толщина линии</label>
          <span class="tuner-val" data-readout="lineWidth"></span>
          <input id="t-lineWidth" type="range" min="0" max="8" step="0.2" data-field="lineWidth">
        </div>

        <div class="tuner-row">
          <label for="t-lineOpacity">Прозрачность линии</label>
          <span class="tuner-val" data-readout="lineOpacity"></span>
          <input id="t-lineOpacity" type="range" min="0" max="1" step="0.02" data-field="lineOpacity">
        </div>

        <label class="tuner-check">
          <span>Пунктирная линия</span>
          <input type="checkbox" data-check="dashed">
        </label>

        <div class="tuner-row" data-dash-row>
          <label for="t-dashLen">Длина штриха</label>
          <span class="tuner-val" data-readout="dashLen"></span>
          <input id="t-dashLen" type="range" min="1" max="14" step="0.2" data-field="dashLen">
        </div>

        <div class="tuner-row" data-dash-row>
          <label for="t-dashGap">Пробел пунктира</label>
          <span class="tuner-val" data-readout="dashGap"></span>
          <input id="t-dashGap" type="range" min="1" max="14" step="0.2" data-field="dashGap">
        </div>
      </section>

      <section class="tuner-section">
        <p class="tuner-section-title">Подпись района</p>
        <div class="tuner-color-row">
          <label for="t-labelColor">Цвет текста</label>
          <span class="tuner-color-wrap">
            <input id="t-labelColor" type="color" data-theme-color="labelColor">
            <input type="text" class="tuner-hex" data-theme-hex="labelColor" maxlength="7" aria-label="Hex текста">
          </span>
        </div>
      </section>
    </div>

    <div class="tuner-foot">
      <button type="button" class="tuner-foot-btn" data-action="reset">Сброс</button>
      <button type="button" class="tuner-foot-btn primary" data-action="copy">Копировать JSON</button>
    </div>
  `;

  mapArea.append(fab, panel);
  mapArea.classList.toggle('tuner-open', open);

  const themeBtn = panel.querySelector('[data-action="theme"]');
  const pauseBtn = panel.querySelector('[data-action="pause"]');
  const copyBtn = panel.querySelector('[data-action="copy"]');
  const dashRows = [...panel.querySelectorAll('[data-dash-row]')];

  function currentThemeBucket() {
    return style[getTheme()];
  }

  function currentConfig() {
    return currentThemeBucket()[activeKind];
  }

  function setReadout(name, text) {
    const el = panel.querySelector(`[data-readout="${name}"]`);
    if (el) el.textContent = text;
  }

  function syncUI() {
    const theme = getTheme();
    const bucket = currentThemeBucket();
    const cfg = currentConfig();

    themeBtn.textContent = theme === 'dark' ? 'Тёмная' : 'Светлая';
    pauseBtn.setAttribute('aria-pressed', String(paused));
    pauseBtn.textContent = paused ? 'Старт' : 'Пауза';

    for (const tab of panel.querySelectorAll('.tuner-tab')) {
      tab.setAttribute('aria-selected', String(tab.dataset.kind === activeKind));
    }

    const gapIdx = Math.max(0, GAP_STEPS.indexOf(cfg.gap));
    panel.querySelector('[data-field="gapIndex"]').value = String(gapIdx);
    setReadout('gap', `${(cfg.gap / DOT_TILE_RATIO).toFixed(1)} px`);

    for (const input of panel.querySelectorAll('input[type="range"][data-field]')) {
      const key = input.dataset.field;
      if (key === 'gapIndex') continue;
      input.value = String(cfg[key]);
    }

    setReadout('dotSize', `${cfg.dotSize.toFixed(2)} px`);
    setReadout('minScale', `${cfg.minScale.toFixed(2)}×`);
    setReadout('waveGain', `+${cfg.waveGain.toFixed(2)}×`);
    setReadout('alphaMin', `${Math.round(cfg.alphaMin * 100)}%`);
    setReadout('alphaMax', `${Math.round(cfg.alphaMax * 100)}%`);
    setReadout('layerOpacity', `${Math.round(cfg.layerOpacity * 100)}%`);
    setReadout('colorMix', `${Math.round(cfg.colorMix * 100)}%`);
    setReadout('speed', cfg.speed.toFixed(2));
    setReadout('freq', `${cfg.freq}×`);
    setReadout('warp', cfg.warp.toFixed(2));
    setReadout('power', cfg.power.toFixed(2));
    setReadout('tintOpacity', `${Math.round(cfg.tintOpacity * 100)}%`);
    setReadout('lineWidth', `${cfg.lineWidth.toFixed(1)} px`);
    setReadout('lineOpacity', `${Math.round(cfg.lineOpacity * 100)}%`);
    setReadout('dashLen', cfg.dashLen.toFixed(1));
    setReadout('dashGap', cfg.dashGap.toFixed(1));

    for (const inp of panel.querySelectorAll('input[data-color]')) {
      const k = inp.dataset.color;
      inp.value = cfg[k];
      const hex = panel.querySelector(`input[data-hex="${k}"]`);
      if (hex) hex.value = cfg[k];
    }

    const labelInput = panel.querySelector('input[data-theme-color="labelColor"]');
    const labelHex = panel.querySelector('input[data-theme-hex="labelColor"]');
    if (labelInput) labelInput.value = bucket.labelColor;
    if (labelHex) labelHex.value = bucket.labelColor;

    const dashCheck = panel.querySelector('input[data-check="dashed"]');
    dashCheck.checked = Boolean(cfg.dashed);
    for (const row of dashRows) row.classList.toggle('tuner-sub-hidden', !cfg.dashed);

    for (const btn of panel.querySelectorAll('[data-dir]')) {
      btn.setAttribute('aria-pressed', String(btn.dataset.dir === cfg.direction));
    }
  }

  function emit() {
    saveOutageStyle(style);
    syncUI();
    onStyleChange(style);
  }

  function setOpen(next) {
    open = next;
    panel.hidden = !open;
    fab.hidden = open;
    mapArea.classList.toggle('tuner-open', open);
  }

  fab.addEventListener('click', () => setOpen(true));

  panel.addEventListener('click', async event => {
    const actionBtn = event.target.closest('[data-action]');
    if (actionBtn) {
      const action = actionBtn.dataset.action;
      if (action === 'close') setOpen(false);
      else if (action === 'theme') {
        onThemeToggle();
        syncUI();
      } else if (action === 'pause') {
        paused = !paused;
        onPauseChange(paused);
        syncUI();
      } else if (action === 'reset') {
        const fresh = createDefaultOutageStyle();
        const theme = getTheme();
        style[theme][activeKind] = fresh[theme][activeKind];
        style[theme].labelColor = fresh[theme].labelColor;
        emit();
      } else if (action === 'copy') {
        const text = JSON.stringify(style, null, 2);
        try {
          await navigator.clipboard.writeText(text);
          copyBtn.textContent = 'Скопировано!';
          setTimeout(() => { copyBtn.textContent = 'Копировать JSON'; }, 1600);
        } catch {
          window.prompt('Скопируйте JSON настроек:', text);
        }
      }
      return;
    }

    const tab = event.target.closest('.tuner-tab');
    if (tab) {
      activeKind = tab.dataset.kind;
      syncUI();
      return;
    }

    const dirBtn = event.target.closest('[data-dir]');
    if (dirBtn) {
      currentConfig().direction = dirBtn.dataset.dir;
      emit();
    }
  });

  panel.addEventListener('input', event => {
    const target = event.target;
    const cfg = currentConfig();

    if (target.dataset.field) {
      const key = target.dataset.field;
      if (key === 'gapIndex') {
        cfg.gap = GAP_STEPS[Number(target.value)] ?? 8;
      } else {
        cfg[key] = Number(target.value);
      }
      emit();
      return;
    }

    if (target.dataset.color) {
      cfg[target.dataset.color] = target.value;
      emit();
      return;
    }

    if (target.dataset.hex) {
      const val = target.value.trim();
      if (/^#[0-9a-fA-F]{6}$/.test(val)) {
        cfg[target.dataset.hex] = val;
        emit();
      }
      return;
    }

    if (target.dataset.themeColor) {
      currentThemeBucket()[target.dataset.themeColor] = target.value;
      emit();
      return;
    }

    if (target.dataset.themeHex) {
      const val = target.value.trim();
      if (/^#[0-9a-fA-F]{6}$/.test(val)) {
        currentThemeBucket()[target.dataset.themeHex] = val;
        emit();
      }
      return;
    }

    if (target.dataset.check === 'dashed') {
      cfg.dashed = target.checked;
      emit();
    }
  });

  syncUI();

  return {
    syncTheme: syncUI,
    destroy() {
      mapArea.classList.remove('tuner-open');
      fab.remove();
      panel.remove();
    }
  };
}
