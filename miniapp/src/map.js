import {LngLatBounds, Map as LibreMap, Marker, ScaleControl, setWorkerUrl} from 'maplibre-gl';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import 'maplibre-gl/dist/maplibre-gl.css';
import districts from './geo/districts.json';
import municipalities from './geo/municipal-districts.json';
import basemap from './geo/basemap.json';
import republic from './geo/chechnya.json';
import towns from './geo/towns.json';
import {createMapStyle, installStreetDetail} from './map-style.js';
import {createDefaultOutageStyle, createOutageDots, DOT_TILE_RATIO} from './outage-dots.js';
import {createMapPlacePopup} from './map-place-popup.js';
import {ESTIMATED_SECTION} from './notice-streets.js';
import {installSettlementMap, PLACE_HIT_LAYERS} from './settlement-map.js';

setWorkerUrl(workerUrl);

const STREET_HIT_LAYERS = ['notice-street-lines', 'notice-street-estimates'];
const cityBounds = new LngLatBounds([45.525, 43.157, 45.796, 43.431]);
const groznyCenter = towns.features.find(town => town.properties.name === 'Грозный').geometry.coordinates;
for (const district of districts.features) cityBounds.extend(district.bbox);
const republicBounds = republic.bbox;
const allDistricts = [...municipalities.features, ...districts.features];
const cityDistrictIds = new Set(districts.features.map(area => area.id));
const districtsById = new Map(allDistricts.map(area => [area.id, area]));

function extendNoticeBounds(bounds, features) {
  for (const feature of features) {
    bounds.extend(feature.geometry.type === 'Point' ? feature.geometry.coordinates : feature.bbox);
  }
  return bounds;
}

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
  const styles = getComputedStyle(container);
  const topSheet = parseFloat(styles.getPropertyValue('--map-covered-top')) || 0;
  const bottomSheet = parseFloat(styles.getPropertyValue('--map-covered-bottom')) || 0;
  const edge = Math.min(22, Math.round(container.clientWidth * 0.055), Math.floor(container.clientHeight / 8));
  return {
    top: Math.min(Math.max(0, topSheet) + edge, Math.floor(container.clientHeight * 0.45)),
    left: edge,
    right: edge,
    bottom: Math.min(Math.max(0, bottomSheet) + edge, Math.floor(container.clientHeight * 0.78))
  };
}

/** The overview is bundled with the Mini App. Detailed tiles load at street level. */
export async function createOutageMap(
  container,
  {theme = 'light', outageStyle, desktopLayout, zoneApi, authenticated, onSelect, onMove, onInteract, onPopupChange} = {}
) {
  const map = new LibreMap({
    container,
    style: createMapStyle(theme, new URL('./', document.baseURI).href),
    center: groznyCenter,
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
    locale: {'Map.Title': 'Карта объявленных отключений в Чечне', 'ScaleControl.Kilometers': 'км', 'ScaleControl.Meters': 'м'}
  });
  map.touchZoomRotate.disableRotation();
  map.keyboard.disableRotation();

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  let styleConfig = outageStyle || createDefaultOutageStyle();
  let animationPaused = false;
  let dotFrameId = 0;
  let lastDotDraw = 0;
  let dotsOrigin;
  let lastElapsed = 0;
  const renderFullDots = createOutageDots(() => styleConfig[theme].full);
  const renderPartialDots = createOutageDots(() => styleConfig[theme].partial);
  let fullVisible = false;
  let partialVisible = false;

  function applyPaintFromStyle() {
    const bucket = styleConfig[theme];
    const full = bucket.full;
    const partial = bucket.partial;

    map.setPaintProperty('district-notice-fill', 'fill-color', full.tintColor);
    map.setPaintProperty('district-notice-fill', 'fill-opacity',
      ['case', ['get', 'selected'], Math.min(1, Number((full.tintOpacity * 1.28).toFixed(3))), full.tintOpacity]);

    map.setPaintProperty('district-notice-glow', 'fill-opacity',
      ['case', ['get', 'selected'], full.layerOpacity, Number((full.layerOpacity * 0.88).toFixed(3))]);

    map.setPaintProperty('district-notice-partial-tint', 'fill-color', partial.tintColor);
    map.setPaintProperty('district-notice-partial-tint', 'fill-opacity',
      ['case', ['get', 'selected'], Math.min(1, Number((partial.tintOpacity * 1.28).toFixed(3))), partial.tintOpacity]);

    map.setPaintProperty('district-notice-hatch', 'fill-opacity',
      ['case', ['get', 'selected'], partial.layerOpacity, Number((partial.layerOpacity * 0.88).toFixed(3))]);

    map.setPaintProperty('district-notice-outline', 'line-color', full.lineColor);
    map.setPaintProperty('district-notice-outline', 'line-width',
      full.lineWidth <= 0 ? 0 : ['case', ['get', 'selected'], Number((full.lineWidth * 1.35).toFixed(2)), full.lineWidth]);
    map.setPaintProperty('district-notice-outline', 'line-opacity', full.lineOpacity);
    map.setPaintProperty('district-notice-outline', 'line-dasharray', full.dashed ? [full.dashLen, full.dashGap] : undefined);

    map.setPaintProperty('district-notice-outline-partial', 'line-color', partial.lineColor);
    map.setPaintProperty('district-notice-outline-partial', 'line-width',
      partial.lineWidth <= 0 ? 0 : ['case', ['get', 'selected'], Number((partial.lineWidth * 1.35).toFixed(2)), partial.lineWidth]);
    map.setPaintProperty('district-notice-outline-partial', 'line-opacity', partial.lineOpacity);
    map.setPaintProperty('district-notice-outline-partial', 'line-dasharray', partial.dashed ? [partial.dashLen, partial.dashGap] : undefined);

    map.setPaintProperty('district-notice-names', 'text-color', bucket.labelColor);
  }

  try {
    await waitForLoad(map);
    installStreetDetail(map);
    const initialZoom = map.getZoom();
    map.addImage('outage-dots-full', renderFullDots(initialZoom, null), {pixelRatio: DOT_TILE_RATIO});
    map.addImage('outage-dots-partial', renderPartialDots(initialZoom, null), {pixelRatio: DOT_TILE_RATIO});
    applyPaintFromStyle();
  } catch (error) {
    map.remove();
    throw error;
  }

  let districtState = '';
  let activeOutageDistrictIds = new Set();
  let selectedAreas = [];
  let selectedPlaces = [];
  let selectedStreets = [];
  let glowAreas = [];
  let focused = null;
  let overview = cityBounds;
  let overviewPlacesOnly = false;
  let autoFrame = true;
  let zoomTarget = null;
  let lastSize;

  function setPickedDistrict(feature) {
    map.getSource('picked-district')?.setData({
      type: 'FeatureCollection',
      features: feature ? [feature] : [],
    });
  }

  let settlementMap;
  const placePopup = createMapPlacePopup(map, {
    zoneApi,
    authenticated,
    onClose() {
      setPickedDistrict(null);
      settlementMap?.clearPicker();
      onPopupChange?.();
    },
  });

  function openPlacePopup(target, lngLat, pickedDistrictFeature = null) {
    setPickedDistrict(pickedDistrictFeature);
    placePopup.open(target, lngLat);
    onPopupChange?.();
  }

  settlementMap = installSettlementMap(map, {
    onPickPlace(place, {hasOutage}) {
      const district = place.properties.district;
      openPlacePopup(
        {
          kind: 'settlement',
          name: place.properties.name,
          district,
          subtitle: district === 'городской округ Грозный' ? 'Грозный' : district || '',
          hasOutage,
        },
        place.geometry.coordinates,
        null
      );
    },
  });
  const scaleControl = new ScaleControl({maxWidth: 88});
  const townSize = map.getLayoutProperty('town-names', 'text-size');
  const districtLabel = document.createElement('div');
  districtLabel.className = 'selected-district-label';
  const districtMarker = new Marker({element: districtLabel});

  function setDesktopControls() {
    map.setGlobalStateProperty('desktop', Boolean(desktopLayout?.matches));
    if (desktopLayout?.matches) {
      map.addControl(scaleControl, 'bottom-right');
      const capital = ['==', ['get', 'name'], 'Грозный'];
      map.setLayoutProperty('town-names', 'text-size', ['interpolate', ['linear'], ['zoom'],
        6, ['case', capital, 14, 11], 11, ['case', capital, 32, 13], 14, ['case', capital, 34, 15]]);
    } else {
      if (map.hasControl(scaleControl)) map.removeControl(scaleControl);
      map.setLayoutProperty('town-names', 'text-size', townSize);
    }
  }
  setDesktopControls();
  desktopLayout?.addEventListener('change', setDesktopControls);

  function refreshDotsNow(elapsed = null) {
    const zoom = map.getZoom();
    map.updateImage('outage-dots-full', renderFullDots(zoom, elapsed));
    map.updateImage('outage-dots-partial', renderPartialDots(zoom, elapsed));
    map.triggerRepaint();
  }

  function stopDotAnimation() {
    if (!dotFrameId) return;
    cancelAnimationFrame(dotFrameId);
    dotFrameId = 0;
    dotsOrigin = undefined;
  }

  function stepDots(now) {
    dotFrameId = 0;
    if (!fullVisible && !partialVisible) return;
    if (now - lastDotDraw >= 32) {
      lastDotDraw = now;
      dotsOrigin ??= now - lastElapsed;
      lastElapsed = now - dotsOrigin;
      const zoom = map.getZoom();
      if (fullVisible) map.updateImage('outage-dots-full', renderFullDots(zoom, lastElapsed));
      if (partialVisible) map.updateImage('outage-dots-partial', renderPartialDots(zoom, lastElapsed));
      map.triggerRepaint();
    }
    dotFrameId = requestAnimationFrame(stepDots);
  }

  function syncGlow() {
    const bounds = map.getBounds();
    const canAnimate = !animationPaused && !document.hidden && !reducedMotion.matches && container.clientWidth > 0;
    const inView = glowAreas.filter(area => bounds.intersects(area.bbox));
    fullVisible = canAnimate && inView.some(area => area.properties.full);
    partialVisible = canAnimate && inView.some(area => area.properties.partial);
    const visible = fullVisible || partialVisible;
    if (!visible) {
      stopDotAnimation();
      if (inView.length > 0 && (reducedMotion.matches || animationPaused)) {
        refreshDotsNow(animationPaused ? lastElapsed : null);
      }
      return;
    }
    if (!dotFrameId) {
      lastDotDraw = 0;
      dotFrameId = requestAnimationFrame(stepDots);
    }
  }
  document.addEventListener('visibilitychange', syncGlow);
  reducedMotion.addEventListener('change', syncGlow);
  map.on('moveend', syncGlow);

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
    const bounds = focused ? extendNoticeBounds(new LngLatBounds(), focused.features) : overview;
    const placesOnly = focused ? focused.target === 'places' : overviewPlacesOnly;
    const camera = map.cameraForBounds(bounds, {
      padding: visiblePadding(container), absolutePadding: true,
      maxZoom: placesOnly ? 12 : map.getMaxZoom()
    });
    if (camera) {
      if (bounds === cityBounds) {
        camera.center = groznyCenter;
        if (desktopLayout?.matches) {
          // Match the city extent in the 1060 × 794 desktop map, including on smaller laptops.
          camera.zoom = 11.08 + Math.log2(Math.min(container.clientWidth / 1060, container.clientHeight / 794));
        }
      }
      map.easeTo({...camera, duration});
    }
    notifyMove();
  }

  function resize() {
    syncGlow();
    if (!container.clientWidth || !container.clientHeight) return;
    const padding = visiblePadding(container);
    const size = [container.clientWidth, container.clientHeight, padding.top, padding.bottom].join('/');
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

  function showStreetPopup(position, properties) {
    const districtName = districtsById.get(properties.districtId)?.properties.name;
    const place = districtName ? `Грозный · ${districtName}` : 'Грозный';
    openPlacePopup(
      {
        kind: 'street',
        name: properties.name,
        bareName: properties.bareName || properties.name,
        districtId: properties.districtId || '',
        roadKind: properties.roadKind || '',
        estimated: properties.estimated,
        subtitle: properties.estimated ? ESTIMATED_SECTION : place,
        hasOutage: !properties.estimated,
      },
      position,
      null
    );
  }

  function focusNotice(target, street) {
    target ??= selectedStreets.length ? 'streets' : selectedPlaces.length ? 'places' : 'districts';
    const features = street ? [street] : target === 'streets' ? selectedStreets : target === 'places' ? selectedPlaces : selectedAreas;
    if (street) {
      const line = street.geometry.coordinates.reduce((a, b) => a.length >= b.length ? a : b);
      const middle = Math.floor(line.length / 2);
      const [x, y] = line[middle - 1];
      showStreetPopup([(x + line[middle][0]) / 2, (y + line[middle][1]) / 2], street.properties);
    } else {
      placePopup.close();
    }
    if (!features.length || (autoFrame && focused?.target === target && sameTargets(focused.features, features))) return;
    focused = {features, target};
    overview = target === 'places' || (target === 'districts' && selectedAreas.some(area => municipalities.features.includes(area))) ? republicBounds : cityBounds;
    frame(360);
  }

  map.on('movestart', event => {
    if (event.originalEvent) {
      autoFrame = false;
      onInteract?.();
    }
  });
  map.on('moveend', () => {
    zoomTarget = null;
    notifyMove();
  });
  map.on('click', event => {
    const {x, y} = event.point;
    const placeHits = map.queryRenderedFeatures([[x - 6, y - 6], [x + 6, y + 6]], {layers: PLACE_HIT_LAYERS});
    if (placeHits.length) {
      const chosen =
        placeHits.find(feature => feature.layer.id === 'selected-place-dots' || feature.layer.id === 'selected-place-names') ??
        placeHits.find(feature => feature.layer.id === 'town-centres' || feature.layer.id === 'town-names') ??
        placeHits[0];
      if (settlementMap.pickFeature(chosen)) return;
    }

    const [street] = map.queryRenderedFeatures([[x - 4, y - 4], [x + 4, y + 4]], {layers: STREET_HIT_LAYERS});
    if (street) {
      showStreetPopup(event.lngLat, street.properties);
      return;
    }

    const noticeLayers = ['district-notice-outline', 'district-notice-outline-partial', 'district-notice-hit'];
    const noticeHits = map.queryRenderedFeatures([[x - 3, y - 3], [x + 3, y + 3]], {layers: noticeLayers});
    const noticeHit = noticeHits.find(feature => selectedAreas.some(area => area.id === feature.properties.id)) ?? noticeHits[0];
    if (noticeHit) {
      const districtId = noticeHit.properties.id;
      const switched = onSelect?.(districtId);
      if (!switched) {
        const area = districtsById.get(districtId);
        if (area) {
          openPlacePopup(
            {
              kind: 'district',
              id: area.id,
              name: area.properties.name,
              subtitle: cityDistrictIds.has(area.id) ? 'Грозный' : 'Муниципальный район',
              hasOutage: true,
            },
            event.lngLat,
            null
          );
        }
      }
      return;
    }

    const districtHits = map.queryRenderedFeatures(event.point, {layers: ['city-district-hit', 'municipal-district-hit']});
    const districtHit =
      districtHits.find(feature => feature.layer.id === 'city-district-hit') ?? districtHits[0];
    if (districtHit) {
      const districtId = districtHit.properties.id || districtHit.id;
      const area = districtsById.get(districtId);
      if (area) {
        openPlacePopup(
          {
            kind: 'district',
            id: area.id,
            name: area.properties.name,
            subtitle: cityDistrictIds.has(area.id) ? 'Грозный' : 'Муниципальный район',
            hasOutage: activeOutageDistrictIds.has(area.id),
          },
          event.lngLat,
          activeOutageDistrictIds.has(area.id) ? null : area
        );
        return;
      }
    }

    placePopup.close();
    onInteract?.();
  });
  const hitLayers = [
    ...PLACE_HIT_LAYERS,
    ...STREET_HIT_LAYERS,
    'district-notice-hit',
    'city-district-hit',
    'municipal-district-hit',
  ];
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
      applyPaintFromStyle();
      refreshDotsNow(animationPaused ? lastElapsed : null);
      syncGlow();
    },
    setOutageStyle(nextStyle) {
      styleConfig = nextStyle;
      applyPaintFromStyle();
      refreshDotsNow(reducedMotion.matches ? null : lastElapsed);
      syncGlow();
    },
    setAnimationPaused(paused) {
      animationPaused = Boolean(paused);
      syncGlow();
    },
    setNotices(notices, current, streets, resetView) {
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
        const city = marks.find(area => area.properties.selected && !area.properties.labelPoint);
        if (selectedAreas.length === 1 && city) {
          districtLabel.textContent = city.properties.name;
          districtLabel.dataset.kind = city.properties.full ? 'full' : city.properties.partial ? 'partial' : 'unknown';
          districtMarker.setLngLat(new LngLatBounds(city.bbox).getCenter()).addTo(map);
        } else districtMarker.remove();
      }

      glowAreas = marks.filter(({properties: p}) => p.full || p.partial);
      activeOutageDistrictIds = new Set(marks.map(area => area.id));
      syncGlow();
      selectedPlaces = settlementMap.update(notices, current);
      map.setGlobalStateProperty('streetOverview', !current && streets.length > 0);
      const streetsChanged = !sameTargets(selectedStreets, streets);
      if (streetsChanged) {
        placePopup.close();
        selectedStreets = streets;
        map.getSource('notice-streets').setData({type: 'FeatureCollection', features: streets});
      }
      if (!current) {
        if (resetView || focused) placePopup.close();
        focused = null;
        const features = [...marks, ...streets, ...selectedPlaces];
        overview = features.length ? extendNoticeBounds(new LngLatBounds(), features) : cityBounds;
        overviewPlacesOnly = !marks.length && !streets.length && selectedPlaces.length > 0;
        if (resetView || autoFrame) frame(resetView && features.length ? 320 : 0);
        else notifyMove();
        return 0;
      }
      if (focused && (focused.target === 'streets' ? streetsChanged :
        !sameTargets(focused.features, focused.target === 'places' ? selectedPlaces : selectedAreas))) {
        focused = null;
        autoFrame = false;
        notifyMove();
      }
      return selectedAreas.length || selectedStreets.length || selectedPlaces.length;
    },
    get selectedPlaceCount() { return selectedPlaces.length; },
    get selectedStreetCount() { return selectedStreets.length; },
    hasPlacePopup() { return placePopup.isOpen(); },
    closePlacePopup() { placePopup.close(); },
    focusNotice,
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
      desktopLayout?.removeEventListener('change', setDesktopControls);
      placePopup.destroy();
      districtMarker.remove();
      document.removeEventListener('visibilitychange', syncGlow);
      reducedMotion.removeEventListener('change', syncGlow);
      map.off('moveend', syncGlow);
      stopDotAnimation();
      observer.disconnect();
      map.remove();
    }
  };
}
