import {Popup} from 'maplibre-gl';
import settlements from './geo/settlements.json';
import towns from './geo/towns.json';
import {noticePlaces} from './notice-places.js';
import './settlement-map.css';

export function installSettlementMap(map) {
  const collection = features => ({type: 'FeatureCollection', features});
  const townIds = new Set(towns.features.map(town => town.id));
  const base = settlements.features.filter(place => !townIds.has(place.id));
  const themed = (light, dark) => ['case', ['==', ['global-state', 'theme'], 'dark'], dark, light];
  const ink = themed('#50565b', '#c1c6cb');
  const paper = themed('#fffdf8', '#23272c');
  const accent = themed('#ac4129', '#ff967d');
  map.addSource('settlements', {type: 'geojson', data: collection(base)});
  map.addSource('selected-places', {type: 'geojson', data: collection([])});
  function points(id, source, minzoom, radius, color, stroke) {
    map.addLayer({id, source, type: 'circle', minzoom, paint: {
      'circle-radius': radius, 'circle-color': color,
      'circle-stroke-color': paper, 'circle-stroke-width': stroke
    }});
  }
  function names(id, source, color, size, beforeId) {
    map.addLayer({id, source, type: 'symbol', layout: {
      'text-field': ['get', 'name'], 'text-font': ['Arial', 'sans-serif'], 'text-size': size,
      'text-variable-anchor': ['top', 'bottom', 'left', 'right'], 'text-radial-offset': 0.6,
      'text-padding': 2
    }, paint: {'text-color': color, 'text-halo-color': paper, 'text-halo-width': 1.5}}, beforeId);
  }
  points('settlement-dots', 'settlements', 0, ['interpolate', ['linear'], ['zoom'], 6, 1, 10, 2.5], ink, 0.75);
  names('settlement-names', 'settlements', ink, 12, 'town-centres');
  points('selected-place-dots', 'selected-places', 0, 5, accent, 2);
  names('selected-place-names', 'selected-places', accent, 14);
  const picker = document.getElementById('place-picker');
  const catalog = new Map([...towns.features, ...settlements.features].map(place => [String(place.id), place]));
  const label = ({properties: {name, district}}) => district ? name + ', ' + district : name;
  const sorted = [...catalog.values()].sort((a, b) => label(a).localeCompare(label(b), 'ru'));
  picker.append(...sorted.map(place => new Option(label(place), String(place.id))));
  picker.hidden = false;
  let popup;
  function showPlace(place) {
    popup?.remove();
    popup = new Popup({closeButton: false, offset: 7, className: 'settlement-popup'})
      .setLngLat(place.geometry.coordinates).setText(place.properties.name).addTo(map);
    picker.value = String(place.id);
    popup.on('close', () => { picker.value = ''; });
  }
  picker.addEventListener('change', event => {
    const place = catalog.get(picker.value);
    if (!place) return;
    map.jumpTo({center: place.geometry.coordinates, zoom: Math.max(10, map.getZoom())}, {originalEvent: event});
    showPlace(place);
  });
  map.on('click', ['selected-place-dots', 'settlement-dots', 'town-centres'], event => {
    showPlace(event.features.find(feature => feature.layer.id === 'selected-place-dots') ?? event.features[0]);
  });
  let title = '';
  let places = [];
  return current => {
    const next = current?.title || '';
    if (next !== title) {
      popup?.remove();
      title = next;
      places = noticePlaces(title, settlements.features);
      const selectedIds = new Set(places.map(place => place.id));
      map.getSource('settlements').setData(collection(base.filter(place => !selectedIds.has(place.id))));
      map.getSource('towns').setData(collection(towns.features.filter(place => !selectedIds.has(place.id))));
      map.getSource('selected-places').setData(collection(places));
    }
    return places;
  };
}
