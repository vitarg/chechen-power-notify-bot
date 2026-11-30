import {LngLatBounds, Map as LibreMap, setWorkerUrl} from 'maplibre-gl';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import 'maplibre-gl/dist/maplibre-gl.css';
import {GeoJsonLayer} from '@deck.gl/layers';
import {MapLibreOverlay} from '@deck.gl/maplibre';
import districts from './geo/districts.json';
import basemap from './geo/basemap.json';
import republic from './geo/chechnya.json';
import {createMapStyle, hatchImage} from './map-style.js';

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
export async function createOutageMap(container, {theme = 'light', onSelect, onMove} = {}) {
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
    locale: {'Map.Title': 'Карта объявленных отключений в Грозном'}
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
  let focused = null;
  let autoFrame = true;
  let zoomTarget = null;
  let lastSize;

  function notifyMove() {
    const zoom = map.getZoom();
    onMove?.({
      canZoomIn: zoom < map.getMaxZoom() - 0.01,
      canZoomOut: zoom > map.getMinZoom(true) + 0.01,
      focused: focused !== null
    });
  }

  function frame(duration) {
    autoFrame = true;
    map.fitBounds(focused?.bbox ?? cityBounds, {
      padding: visiblePadding(container), absolutePadding: true, linear: true, duration
    });
    notifyMove();
  }

  function resize() {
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

  map.on('movestart', event => {
    if (event.originalEvent) autoFrame = false;
  });
  map.on('moveend', () => {
    zoomTarget = null;
    notifyMove();
  });
  map.on('click', event => {
    const {x, y} = event.point;
    const hits = map.queryRenderedFeatures([[x - 3, y - 3], [x + 3, y + 3]], {
      layers: ['outage-outline', 'outage-hatch']
    });
    const district = active.find(feature => hits.some(hit => hit.properties.id === feature.id));
    if (district) onSelect?.(district.id);
  });
  map.on('mouseenter', 'outage-hatch', () => { map.getCanvas().style.cursor = 'pointer'; });
  map.on('mouseleave', 'outage-hatch', () => { map.getCanvas().style.cursor = ''; });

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
    setZones({activeIds, selectedId}) {
      const next = districts.features.filter(feature => activeIds.includes(feature.id));
      const nextSelected = next.some(feature => feature.id === selectedId) ? selectedId : null;
      const sameFeatures = active.length === next.length && active.every((feature, index) => feature === next[index]);
      if (sameFeatures && selected === nextSelected) return;
      active = next;
      selected = nextSelected;
      map.setGlobalStateProperty('selectedZone', selected ?? '');
      if (!sameFeatures) map.getSource('outages').setData({type: 'FeatureCollection', features: active});
      paintZones();
      if (focused && !active.includes(focused)) {
        focused = null;
        frame(260);
      }
    },
    focusZone(id) {
      const district = active.find(feature => feature.id === id);
      if (district) {
        focused = district;
        frame(360);
      }
    },
    showCity() {
      focused = null;
      frame(320);
    },
    zoomBy(delta) {
      const next = (zoomTarget ?? map.getZoom()) + delta;
      autoFrame = false;
      map.stop();
      zoomTarget = Math.max(map.getMinZoom(true), Math.min(map.getMaxZoom(), next));
      if (delta < 0 && zoomTarget === map.getMinZoom(true)) {
        focused = null;
        map.fitBounds(republicBounds, {padding: visiblePadding(container), absolutePadding: true, duration: 220});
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
