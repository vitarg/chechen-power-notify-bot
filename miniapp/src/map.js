import {LngLatBounds, Map as LibreMap, setWorkerUrl} from 'maplibre-gl';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import 'maplibre-gl/dist/maplibre-gl.css';
import districts from './geo/districts.json';
import municipalities from './geo/municipal-districts.json';
import basemap from './geo/basemap.json';
import republic from './geo/chechnya.json';
import {createMapStyle, hatchImage, installBuildings} from './map-style.js';
import {installSettlementMap} from './settlement-map.js';

setWorkerUrl(workerUrl);

const cityBounds = new LngLatBounds([45.525, 43.157, 45.796, 43.431]);
for (const district of districts.features) cityBounds.extend(district.bbox);
const republicBounds = republic.bbox;
const allDistricts = [...municipalities.features, ...districts.features];

function waitForLoad(map) {
  return new Promise((resolve, reject) => {
    function loaded() {
      map.off('error', failed);
      resolve();
    }
    function failed(event) {
      map.off('load', loaded);
      reject(event.error);
    }
    map.once('load', loaded);
    map.once('error', failed);
  });
}

function visiblePadding(container) {
  const sheet = parseFloat(getComputedStyle(container).getPropertyValue('--map-covered-bottom')) || 0;
  const edge = Math.min(22, Math.round(container.clientWidth * 0.055), Math.floor(container.clientHeight / 8));
  return {
    top: edge, left: edge, right: edge,
    bottom: Math.min(Math.max(0, sheet) + edge, Math.floor(container.clientHeight * 0.78))
  };
}

// One soft pass across the selected area. The transparent endpoints also serve as the resting frame.
function noticeGlow(image, progress) {
  const strength = Math.sin(Math.PI * progress) ** 2;
  for (let x = 0; x < image.width; x++) {
    const wave = (1 + Math.cos(2 * Math.PI * (x / image.width - progress))) / 2;
    image.data[x * 4] = 255;
    image.data[x * 4 + 1] = 118;
    image.data[x * 4 + 2] = 83;
    image.data[x * 4 + 3] = Math.round(255 * strength * wave ** 2);
  }
}

/** The overview is bundled with the Mini App. Building tiles load at street level. */
export async function createOutageMap(container, {theme = 'light', regionalOverview = true, onSelect, onMove} = {}) {
  const map = new LibreMap({
    container,
    style: createMapStyle(theme, new URL(import.meta.env.BASE_URL, location.origin).href),
    center: [45.66, 43.293],
    zoom: 10,
    minZoom: basemap.regionMinZoom,
    maxZoom: 18,
    maxBounds: basemap.regionTileBounds,
    maxPitch: 0,
    touchPitch: false,
    dragRotate: false,
    renderWorldCopies: false,
    attributionControl: false,
    trackResize: false,
    locale: {'Map.Title': 'Карта объявленных отключений в Чечне'}
  });
  map.touchZoomRotate.disableRotation();
  map.keyboard.disableRotation();

  const glow = new ImageData(512, 1);
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  let glowTimer;
  try {
    await waitForLoad(map);
    installBuildings(map);
    map.addImage('outage-glow', glow);
    map.addImage('outage-stripes', hatchImage(theme === 'dark' ? '#ff967d' : '#b8482f'), {pixelRatio: 2});
  } catch (error) {
    map.remove();
    throw error;
  }

  let districtState = '';
  let selectedAreas = [];
  const updatePlaces = installSettlementMap(map);
  let selectedPlaces = [];
  let noticeId;
  let focused = null;
  let overview = cityBounds;
  let noticeDate;
  let regionShown = false;
  let autoFrame = true;
  let zoomTarget = null;
  let lastSize;

  function animateSelection(visible) {
    clearInterval(glowTimer);
    const started = performance.now();
    function draw() {
      const moving = visible && !reducedMotion.matches && !document.hidden && container.clientWidth > 0;
      const progress = moving ? Math.min(1, (performance.now() - started) / 4800) : 1;
      noticeGlow(glow, progress);
      map.updateImage('outage-glow', glow);
      map.triggerRepaint();
      if (progress === 1) clearInterval(glowTimer);
    }
    glowTimer = setInterval(draw, 65);
    draw();
  }

  function notifyMove() {
    const zoom = map.getZoom();
    onMove?.({
      canZoomIn: zoom < map.getMaxZoom() - 0.01,
      canZoomOut: zoom > map.getMinZoom(true) + 0.01,
      focused: focused !== null,
      regionalFocus: focused !== null && overview === republicBounds
    });
  }

  function frame(duration) {
    autoFrame = true;
    if (!container.clientWidth || !container.clientHeight) return;
    const bounds = focused ? focused.features.reduce((box, feature) =>
      box.extend(feature.geometry.type === 'Point' ? feature.geometry.coordinates : feature.bbox), new LngLatBounds()) : overview;
    map.fitBounds(bounds, {
      padding: visiblePadding(container), absolutePadding: true, linear: true, duration,
      maxZoom: focused?.places ? 12 : map.getMaxZoom()
    });
    notifyMove();
  }

  function resize() {
    if (!container.clientWidth || !container.clientHeight) return;
    const padding = visiblePadding(container);
    const size = [container.clientWidth, container.clientHeight, padding.bottom].join('/');
    if (lastSize === size) return;
    lastSize = size;
    map.resize();
    map.setMinZoom(basemap.regionMinZoom);
    const overview = map.cameraForBounds(republicBounds, {padding, absolutePadding: true});
    if (overview) map.setMinZoom(Math.max(basemap.regionMinZoom, overview.zoom));
    if (autoFrame) frame(0);
    else map.setPadding(padding);
  }

  function sameTargets(left, right) {
    return left.length === right.length && left.every((feature, i) => feature === right[i]);
  }

  function focusNotice(target) {
    const places = target !== 'districts' && selectedPlaces.length > 0;
    const features = places ? selectedPlaces : selectedAreas;
    if (!features.length || (autoFrame && focused?.places === places && sameTargets(focused.features, features))) return;
    focused = {features, places};
    overview = places || selectedAreas.some(area => municipalities.features.includes(area)) ? republicBounds : cityBounds;
    frame(360);
  }

  function showOverview() {
    focused = null;
    frame(320);
  }

  map.on('movestart', event => {
    if (event.originalEvent) autoFrame = false;
  });
  map.on('moveend', () => {
    zoomTarget = null;
    notifyMove();
  });
  map.on('click', event => {
    if (map.queryRenderedFeatures(event.point, {layers: ['selected-place-dots', 'settlement-dots', 'town-centres']}).length) return;
    const {x, y} = event.point;
    const layers = ['district-notice-outline', 'district-notice-hit'];
    const hits = map.queryRenderedFeatures([[x - 3, y - 3], [x + 3, y + 3]], {layers});
    const hit = hits.find(feature => selectedAreas.some(area => area.id === feature.properties.id)) ?? hits[0];
    if (hit) onSelect?.(hit.properties.id);
  });
  const hitLayers = ['district-notice-hit'];
  map.on('mouseenter', hitLayers, () => { map.getCanvas().style.cursor = 'pointer'; });
  map.on('mouseleave', hitLayers, () => { map.getCanvas().style.cursor = ''; });

  const observer = new ResizeObserver(resize);
  observer.observe(container);
  resize();

  return {
    setTheme(nextTheme) {
      if (nextTheme === theme) return;
      theme = nextTheme;
      map.setGlobalStateProperty('theme', theme);
      map.updateImage('outage-stripes', hatchImage(theme === 'dark' ? '#ff967d' : '#b8482f'));
    },
    setNotices(notices, current, date, focusDistricts = false) {
      if (noticeDate !== date) {
        noticeDate = date;
        regionShown = false;
      }
      const marks = [];
      selectedAreas = [];
      for (const area of allDistricts) {
        const mentions = notices.filter(item => item.zoneId === area.id || item.districtIds?.includes(area.id));
        if (!mentions.length) continue;
        const selected = mentions.includes(current);
        const relevant = selected ? [current] : mentions;
        const full = relevant.some(item => item.zoneId === area.id || item.fullDistrictIds?.includes(area.id));
        const partial = !full && relevant.some(item => item.partialDistrictIds?.includes(area.id));
        if (selected) selectedAreas.push(area);
        marks.push({...area, properties: {...area.properties, id: area.id, selected, full, partial}});
      }
      const state = marks.map(({properties: p}) => [p.id, p.selected, p.full, p.partial].join(':')).join('|');
      const districtsChanged = state !== districtState;
      if (districtsChanged) {
        districtState = state;
        map.getSource('district-notices').setData({type: 'FeatureCollection', features: marks});
        const labels = marks.filter(area => area.properties.labelPoint).map(({id, properties}) => ({
          type: 'Feature', id, properties, geometry: {type: 'Point', coordinates: properties.labelPoint}
        }));
        map.getSource('district-notice-labels').setData({type: 'FeatureCollection', features: labels});
      }

      if (noticeId !== current?.id || districtsChanged) {
        animateSelection(marks.some(({properties: p}) => p.selected && (p.full || p.partial)));
      }
      const previousPlaces = selectedPlaces;
      selectedPlaces = updatePlaces(current);
      if (focusDistricts) {
        focusNotice('districts');
      } else if (regionalOverview && marks.some(mark => municipalities.features.some(area => area.id === mark.id)) && !regionShown) {
        regionShown = true;
        if (focused || overview !== republicBounds || !autoFrame) {
          overview = republicBounds;
          showOverview();
        }
      } else if (selectedPlaces.length && (noticeId !== current?.id || previousPlaces !== selectedPlaces)) {
        focusNotice();
      } else if (!regionalOverview && noticeId !== current?.id &&
          selectedAreas.some(area => municipalities.features.includes(area))) {
        focusNotice('districts');
      } else if (focused) {
        const targets = focused.places && selectedPlaces.length ? selectedPlaces : selectedAreas;
        if (!targets.length) showOverview();
        else if (!sameTargets(focused.features, targets)) focusNotice(focused.places ? 'places' : 'districts');
      }
      noticeId = current?.id;
      return selectedAreas.length || selectedPlaces.length;
    },
    get selectedPlaceCount() { return selectedPlaces.length; },
    focusNotice,
    showOverview,
    zoomBy(delta) {
      const next = (zoomTarget ?? map.getZoom()) + delta;
      autoFrame = false;
      map.stop();
      zoomTarget = Math.max(map.getMinZoom(true), Math.min(map.getMaxZoom(), next));
      if (delta < 0 && zoomTarget === map.getMinZoom(true)) {
        focused = null;
        overview = republicBounds;
        frame(220);
      } else {
        map.zoomTo(zoomTarget, {duration: 220});
      }
    },
    resize,
    destroy() {
      clearInterval(glowTimer);
      observer.disconnect();
      map.remove();
    }
  };
}
