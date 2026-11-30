import {LngLatBounds, Map as LibreMap, setWorkerUrl} from 'maplibre-gl';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import 'maplibre-gl/dist/maplibre-gl.css';
import {GeoJsonLayer} from '@deck.gl/layers';
import {MapLibreOverlay} from '@deck.gl/maplibre';
import districts from './geo/districts.json';
import municipalities from './geo/municipal-districts.json';
import basemap from './geo/basemap.json';
import republic from './geo/chechnya.json';
import {createMapStyle, hatchImage} from './map-style.js';
import {installSettlementMap} from './settlement-map.js';

setWorkerUrl(workerUrl);

const cityBounds = new LngLatBounds([45.525, 43.157, 45.796, 43.431]);
for (const district of districts.features) cityBounds.extend(district.bbox);
const republicBounds = republic.bbox;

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

/** All coordinates, workers, labels, and pattern images are served with the Mini App. */
export async function createOutageMap(container, {theme = 'light', regionalOverview = true, onSelect, onMove} = {}) {
  const map = new LibreMap({
    container,
    style: createMapStyle(theme, new URL(import.meta.env.BASE_URL, location.origin).href),
    center: [45.66, 43.293],
    zoom: 10,
    minZoom: basemap.regionMinZoom,
    maxZoom: 14,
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

  const overlay = new MapLibreOverlay({interleaved: true, layers: []});
  try {
    await waitForLoad(map);
    map.addImage('outage-stripes', hatchImage('rgba(255, 137, 107, 0.72)'), {pixelRatio: 2});
    map.addControl(overlay);
  } catch (error) {
    map.remove();
    throw error;
  }

  let active = [];
  let selected = null;
  let municipalState = '';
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

  function paintZones() {
    const color = theme === 'dark' ? [255, 132, 102] : [230, 101, 72];
    overlay.setProps({layers: [new GeoJsonLayer({
      id: 'district-tint',
      beforeId: 'outage-hatch',
      data: active,
      filled: true,
      stroked: false,
      getFillColor: feature => [...color, feature.id === selected ? 55 : 40],
      updateTriggers: {getFillColor: [theme, selected]}
    })]});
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
    const layers = ['outage-outline', 'outage-hatch', 'district-notice-hit'];
    const hits = map.queryRenderedFeatures([[x - 3, y - 3], [x + 3, y + 3]], {layers});
    const hit = hits.find(feature => selectedAreas.some(area => area.id === feature.properties.id)) ?? hits[0];
    if (hit) onSelect?.(hit.properties.id);
  });
  const hitLayers = ['outage-hatch', 'district-notice-hit'];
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
      paintZones();
    },
    setNotices(notices, current, date, focusDistricts = false) {
      if (noticeDate !== date) {
        noticeDate = date;
        regionShown = false;
      }
      const activeIds = notices.map(item => item.zoneId);
      const next = districts.features.filter(feature => activeIds.includes(feature.id));
      const selectedCity = next.find(feature => feature.id === current?.zoneId);
      const nextSelected = selectedCity?.id ?? null;
      const sameFeatures = active.length === next.length && active.every((feature, index) => feature === next[index]);
      if (!sameFeatures || selected !== nextSelected) {
        active = next;
        selected = nextSelected;
        map.setGlobalStateProperty('selectedZone', selected ?? '');
        if (!sameFeatures) map.getSource('outages').setData({type: 'FeatureCollection', features: active});
        paintZones();
      }

      const mentioned = new Set(notices.flatMap(item => item.districtIds ?? []));
      const entire = new Set(notices.flatMap(item => item.fullDistrictIds ?? []));
      const marks = [];
      selectedAreas = selectedCity ? [selectedCity] : [];
      for (const area of municipalities.features) {
        if (!mentioned.has(area.id)) continue;
        const selected = current?.districtIds?.includes(area.id) ?? false;
        const full = selected ? (current.fullDistrictIds?.includes(area.id) ?? false) : entire.has(area.id);
        if (selected) selectedAreas.push(area);
        marks.push({...area, properties: {...area.properties, id: area.id, selected, full}});
      }
      const state = marks.map(({properties: p}) => [p.id, p.selected, p.full].join(':')).join('|');
      if (state !== municipalState) {
        municipalState = state;
        map.getSource('district-notices').setData({type: 'FeatureCollection', features: marks});
        const labels = marks.filter(area => area.properties.labelPoint).map(({id, properties}) => ({
          type: 'Feature', id, properties, geometry: {type: 'Point', coordinates: properties.labelPoint}
        }));
        map.getSource('district-notice-labels').setData({type: 'FeatureCollection', features: labels});
      }

      const previousPlaces = selectedPlaces;
      selectedPlaces = updatePlaces(current);
      if (focusDistricts) {
        focusNotice('districts');
      } else if (regionalOverview && marks.length && !regionShown) {
        regionShown = true;
        if (focused || overview !== republicBounds || !autoFrame) {
          overview = republicBounds;
          showOverview();
        }
      } else if (selectedPlaces.length && (noticeId !== current?.id || previousPlaces !== selectedPlaces)) {
        focusNotice();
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
      observer.disconnect();
      map.remove();
    }
  };
}
