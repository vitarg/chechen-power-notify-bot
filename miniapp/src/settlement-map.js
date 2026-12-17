import settlements from './geo/settlements.json';
import towns from './geo/towns.json';
import {noticePlaces} from './notice-places.js';
import {visibleSettlements} from './map-style.js';
import './settlement-map.css';

export const PLACE_HIT_LAYERS = [
  'selected-place-dots',
  'selected-place-names',
  'settlement-dots',
  'settlement-names',
  'town-centres',
  'town-names',
];

export function installSettlementMap(map, {onPickPlace} = {}) {
  const collection = features => ({type: 'FeatureCollection', features});
  const townIds = new Set(towns.features.map(town => town.id));
  const base = settlements.features.filter(place => !townIds.has(place.id));
  const themed = (light, dark) => ['case', ['==', ['global-state', 'theme'], 'dark'], dark, light];
  const ink = themed('#50565b', '#c1c6cb');
  const paper = themed('#fffdf8', '#23272c');
  const accent = themed('#ac4129', '#ff967d');
  map.addSource('settlements', {type: 'geojson', data: collection(base)});
  map.addSource('selected-places', {type: 'geojson', data: collection([])});
  const ordinary = {source: 'settlements', filter: visibleSettlements};
  const selected = {source: 'selected-places'};
  function points(id, layer, radius, color, stroke) {
    map.addLayer({id, ...layer, type: 'circle', paint: {
      'circle-radius': radius, 'circle-color': color,
      'circle-stroke-color': paper, 'circle-stroke-width': stroke
    }});
  }
  function names(id, layer, color, size, beforeId) {
    map.addLayer({id, ...layer, type: 'symbol', layout: {
      'text-field': ['get', 'name'], 'text-font': ['Arial', 'sans-serif'], 'text-size': size,
      'text-variable-anchor': ['top', 'bottom', 'left', 'right'], 'text-radial-offset': 0.6,
      'text-padding': 2
    }, paint: {'text-color': color, 'text-halo-color': paper, 'text-halo-width': 1.5}}, beforeId);
  }
  points('settlement-dots', ordinary, 2.5, ink, 0.75);
  names('settlement-names', ordinary, ink, 12, 'town-centres');
  points('selected-place-dots', selected, 5, accent, 2);
  names('selected-place-names', selected, accent, 14);
  const picker = document.getElementById('place-picker');
  // Put settlements last so town IDs inherit full settlement properties (including district).
  const catalog = new Map([...towns.features, ...settlements.features].map(place => [String(place.id), place]));
  const label = ({properties: {name, district}}) => district ? name + ', ' + district : name;
  const sorted = [...catalog.values()].sort((a, b) => label(a).localeCompare(label(b), 'ru'));
  picker.append(...sorted.map(place => new Option(label(place), String(place.id))));
  picker.hidden = false;

  let dayOutageIds = new Set();
  let dayPlaces = [];
  let title = '';
  let places = [];
  let noticesSignature = '';

  function resolvePlace(feature) {
    return catalog.get(String(feature?.id)) ?? feature;
  }

  function pickFeature(rawFeature) {
    const place = resolvePlace(rawFeature);
    if (!place?.geometry?.coordinates) return false;
    picker.value = String(place.id);
    onPickPlace?.(place, {hasOutage: dayOutageIds.has(place.id)});
    return true;
  }

  picker.addEventListener('change', event => {
    const place = catalog.get(picker.value);
    if (!place) return;
    map.jumpTo({center: place.geometry.coordinates, zoom: Math.max(10, map.getZoom())}, {originalEvent: event});
    pickFeature(place);
  });

  function update(notices, current) {
    const nextSignature = (notices ?? []).map(item => item.title || '').join('\n');
    if (nextSignature !== noticesSignature) {
      noticesSignature = nextSignature;
      // noticePlaces treats newlines as separate clauses and deduplicates shared places.
      dayPlaces = noticePlaces(nextSignature, settlements.features);
      dayOutageIds = new Set(dayPlaces.map(place => place.id));
    }
    const next = current ? current.title : noticesSignature;
    if (next !== title) {
      title = next;
      places = current ? noticePlaces(title, settlements.features) : dayPlaces;
      const selectedIds = new Set(places.map(place => place.id));
      map.getSource('settlements').setData(collection(base.filter(place => !selectedIds.has(place.id))));
      map.getSource('towns').setData(collection(towns.features.filter(place => !selectedIds.has(place.id))));
      map.getSource('selected-places').setData(collection(places));
    }
    return places;
  }

  return {
    update,
    pickFeature,
    clearPicker() {
      picker.value = '';
    },
  };
}
