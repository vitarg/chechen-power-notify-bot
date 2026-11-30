import basemap from './geo/basemap.json' with {type: 'json'};
import republic from './geo/chechnya.json' with {type: 'json'};
import towns from './geo/towns.json' with {type: 'json'};
import settlements from './geo/settlements.json' with {type: 'json'};
import municipalities from './geo/municipal-districts.json' with {type: 'json'};

const baseLayer = {source: 'grozny', 'source-layer': 'basemap'};
const themed = (light, dark) => ['case', ['==', ['global-state', 'theme'], 'dark'], dark, light];
const scale = (at10, at12, at14) => ['interpolate', ['linear'], ['zoom'], 10, at10, 12, at12, 14, at14];
const isKind = kind => ['==', ['get', 'kind'], kind];
const land = themed('#eeeae0', '#222a2e');
const ink = themed('#464641', '#d4d9d9');
const waterInk = themed('#496f7b', '#99c7d6');
const regionalName = ['coalesce', ['get', 'name:ru'], ['get', 'name']];
const settlementNames = ['literal', [...new Set(settlements.features.flatMap(({properties}) =>
  [properties.name, properties.registeredName, ...(properties.aliases ?? [])].filter(Boolean)))].sort()];
const backgroundPlace = name => ['!', ['all', ['in', name, settlementNames], ['within', republic.geometry]]];
const isCapital = ['==', ['get', 'name'], 'Грозный'];
const visibleTowns = ['any', ['<', ['get', 'priority'], 2], ['>=', ['zoom'], 8]];
const noticeColor = themed('#b8482f', '#ff967d');

function area(kind, color) {
  return {
    ...baseLayer, id: kind, type: 'fill', filter: isKind(kind),
    paint: {'fill-color': color, 'fill-antialias': false}
  };
}

function line(kind, color, width) {
  return {
    ...baseLayer, id: kind, type: 'line', filter: isKind(kind),
    layout: {'line-cap': 'round', 'line-join': 'round'},
    paint: {'line-color': color, 'line-width': width}
  };
}

function label(kind, size, color, {minzoom = 0, maxzoom = 24, layout = {}} = {}) {
  return {
    ...baseLayer, id: kind + '-text', type: 'symbol', minzoom, maxzoom,
    filter: ['place', 'other-place', 'district-place'].includes(kind)
      ? ['all', isKind(kind), backgroundPlace(['get', 'label'])] : isKind(kind),
    layout: {
      'text-field': ['get', 'label'],
      'text-font': ['Arial', 'sans-serif'],
      'text-size': size,
      'text-max-width': 12,
      'text-padding': 3,
      ...layout
    },
    paint: {'text-color': color, 'text-halo-color': land, 'text-halo-width': 1.6}
  };
}

export function createMapStyle(theme, baseUrl) {
  const [west, south, east, north] = basemap.bounds;
  return {
    version: 8,
    state: {theme: {default: theme}},
    transition: {duration: 0, delay: 0},
    sources: {
      region: {
        type: 'vector', tiles: [baseUrl + basemap.tilePath], bounds: basemap.regionTileBounds,
        minzoom: basemap.regionMinZoom, maxzoom: basemap.regionTileZoom, attribution: basemap.attribution
      },
      republic: {type: 'geojson', data: republic},
      towns: {type: 'geojson', data: towns},
      municipalities: {type: 'geojson', data: municipalities, tolerance: 0.3},
      'district-notices': {type: 'geojson', data: {type: 'FeatureCollection', features: []}, tolerance: 0},
      'district-notice-labels': {type: 'geojson', data: {type: 'FeatureCollection', features: []}},
      'city-coverage': {type: 'geojson', data: {
        type: 'Polygon', coordinates: [[[west, south], [east, south], [east, north], [west, north], [west, south]]]
      }},
      grozny: {
        type: 'vector', tiles: [baseUrl + basemap.tilePath], bounds: basemap.bounds,
        minzoom: basemap.tileZoom, maxzoom: basemap.tileZoom, attribution: basemap.attribution
      }
    },
    layers: [
      {id: 'land', type: 'background', paint: {'background-color': land}},
      {
        id: 'region-ice', type: 'fill', source: 'region', 'source-layer': 'landcover',
        filter: ['==', ['get', 'class'], 'ice'],
        paint: {'fill-color': themed('#f4f3ed', '#444e52')}
      },
      {id: 'republic-land', type: 'fill', source: 'republic', maxzoom: 9,
        paint: {'fill-color': themed('#dbe1c9', '#334038'), 'fill-opacity': 0.6}},
      {
        id: 'region-water', type: 'fill', source: 'region', 'source-layer': 'water',
        paint: {'fill-color': themed('#b4d0d7', '#415e69')}
      },
      {
        id: 'region-rivers', type: 'line', source: 'region', 'source-layer': 'waterway',
        paint: {'line-color': themed('#98bdcb', '#4a7389'), 'line-width': 1}
      },
      {
        id: 'region-roads', type: 'line', source: 'region', 'source-layer': 'transportation',
        filter: ['match', ['get', 'class'], ['motorway', 'trunk', 'primary', 'secondary'], true, false],
        paint: {'line-color': themed('#bcad94', '#677278'), 'line-width': 1.1}
      },
      {
        id: 'republic-outline', type: 'line', source: 'republic', maxzoom: 9,
        paint: {'line-color': themed('#79745e', '#b2bbad'), 'line-width': 1.6}
      },
      {
        id: 'region-towns', type: 'symbol', source: 'region', 'source-layer': 'place',
        filter: ['all', ['match', ['get', 'class'], ['city', 'town', 'village'], true, false],
          backgroundPlace(regionalName)],
        layout: {'symbol-sort-key': ['coalesce', ['get', 'rank'], 20],
          'text-field': regionalName, 'text-font': ['Arial', 'sans-serif'],
          'text-size': 12, 'text-padding': 4},
        paint: {'text-color': ink, 'text-halo-color': land, 'text-halo-width': 1.5}
      },
      {
        id: 'republic-name', type: 'symbol', source: 'region', 'source-layer': 'place', maxzoom: 8,
        filter: ['all', ['==', ['get', 'class'], 'state'], ['==', ['get', 'name:ru'], 'Чечня']],
        layout: {'text-field': ['get', 'name:ru'], 'text-font': ['Arial Bold', 'Arial', 'sans-serif'],
          'text-size': 15, 'text-offset': [0, -1.3]},
        paint: {'text-color': ink, 'text-halo-color': land, 'text-halo-width': 1.5}
      },
      {id: 'city-background', type: 'fill', source: 'city-coverage', minzoom: basemap.tileZoom, paint: {'fill-color': land}},
      area('residential', themed('#e8e3d7', '#2b3539')),
      area('green', themed('#d6dfc7', '#2e4239')),
      area('water', themed('#b4d0d7', '#415e69')),
      line('river', themed('#a6c5ce', '#405c69'), scale(1.15, 2.2, 4)),
      line('sunzha', themed('#84b4c9', '#4a7389'), scale(1.9, 3.8, 6)),
      line('minor', themed('#faf7ec', '#454f54'), scale(0.63, 1.25, 2.8)),
      line('tertiary', themed('#d3c8b1', '#556167'), scale(0.8, 1.65, 3.5)),
      line('secondary', themed('#c9bba1', '#69767a'), scale(1.02, 2.1, 4.4)),
      line('major', themed('#b9a98c', '#839094'), scale(1.22, 2.6, 5.4)),
      {
        id: 'municipal-boundaries', type: 'line', source: 'municipalities', maxzoom: 12,
        paint: {'line-color': themed('#837e6a', '#a4afa5'), 'line-width': 0.9, 'line-opacity': 0.7}
      },
      {
        id: 'district-notice-fill', type: 'fill', source: 'district-notices', filter: ['==', ['get', 'full'], true],
        paint: {'fill-color': noticeColor, 'fill-opacity': ['case', ['get', 'selected'], 0.34, 0.23]}
      },
      {
        id: 'district-notice-glow', type: 'fill', source: 'district-notices',
        filter: ['all', ['==', ['get', 'selected'], true], ['any', ['==', ['get', 'full'], true], ['==', ['get', 'partial'], true]]],
        paint: {'fill-pattern': 'outage-glow', 'fill-opacity': themed(0.14, 0.11)}
      },
      {
        id: 'district-notice-hatch', type: 'fill', source: 'district-notices', filter: ['==', ['get', 'partial'], true],
        paint: {
          'fill-pattern': ['step', ['zoom'], 'outage-stripes', 11, 'outage-stripes-block', 14, 'outage-stripes-street'],
          'fill-opacity': ['case', ['get', 'selected'], 0.85, 0.65]
        }
      },
      {
        id: 'district-notice-outline', type: 'line', source: 'district-notices',
        layout: {'line-join': 'round'},
        paint: {'line-color': noticeColor, 'line-width': ['case', ['get', 'selected'], 2.8, 1.7]}
      },
      {
        id: 'district-notice-hit', type: 'fill', source: 'district-notices',
        paint: {'fill-opacity': 0}
      },
      label('road-label', 11, themed('#716951', '#a9ada6'), {
        minzoom: 12.4,
        layout: {'symbol-placement': 'line', 'symbol-spacing': 300, 'text-offset': [0, -0.65]}
      }),
      label('other-place', 12, ink, {minzoom: 11.7}),
      label('street-point', 10.5, themed('#736b5a', '#a8afb0'), {minzoom: 10.85, maxzoom: 12.4}),
      label('lake-label', 11, waterInk, {minzoom: 11.35, layout: {'text-max-width': 10}}),
      label('district-place', 12, ink, {minzoom: 10.85}),
      label('river-label', scale(11, 12, 14), waterInk),
      label('place', scale(11.5, 13.5, 15), ink),
      {
        id: 'town-centres', type: 'circle', source: 'towns', filter: visibleTowns,
        paint: {'circle-radius': 2.3, 'circle-color': ink, 'circle-stroke-color': land, 'circle-stroke-width': 1.2}
      },
      {
        id: 'town-names', type: 'symbol', source: 'towns',
        filter: visibleTowns,
        layout: {
          'text-field': ['get', 'name'], 'text-font': ['Arial', 'sans-serif'],
          'text-size': ['interpolate', ['linear'], ['zoom'], 6, ['case', isCapital, 14, 11],
            10, ['case', isCapital, 18, 13], 14, ['case', isCapital, 23, 15]],
          'symbol-sort-key': ['get', 'priority'],
          'text-variable-anchor': ['bottom', 'top', 'left', 'right', 'top-left', 'bottom-right', 'top-right', 'bottom-left'],
          'text-radial-offset': 0.5, 'text-padding': 2, 'text-max-width': 14
        },
        paint: {'text-color': ink, 'text-halo-color': land, 'text-halo-width': 1.6}
      },
      {
        id: 'district-notice-names', type: 'symbol', source: 'district-notice-labels', maxzoom: 11,
        layout: {'text-field': ['get', 'name'], 'text-font': ['Arial Bold', 'Arial', 'sans-serif'],
          'text-size': 12, 'text-max-width': 10, 'text-padding': 2,
          'symbol-sort-key': ['case', ['get', 'selected'], 0, 1],
          'text-variable-anchor': ['center', 'top', 'bottom', 'left', 'right'], 'text-radial-offset': 0.4},
        paint: {'text-color': themed('#903c29', '#ffb099'), 'text-halo-color': land, 'text-halo-width': 2}
      }
    ]
  };
}

export function installBuildings(map) {
  const minzoom = 14;
  function showBuildings() {
    if (map.getZoom() < minzoom) return;
    map.off('zoom', showBuildings);
    map.addSource('buildings', {type: 'vector', url: 'https://tiles.openfreemap.org/planet'});
    map.addLayer({
      id: 'buildings', type: 'fill', source: 'buildings', 'source-layer': 'building', minzoom,
      paint: {
        'fill-color': themed('#ccbdad', '#455259'),
        'fill-outline-color': themed('#a49381', '#68767c')
      }
    }, 'minor');
  }
  map.on('zoom', showBuildings);
  showBuildings();
}

// A power-of-two tile gives MapLibre a seamless, screen-sized pattern at every level of zoom.
export function hatchImage(color, size) {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = size;
  const context = canvas.getContext('2d');
  context.strokeStyle = color;
  context.lineWidth = 2.5;
  context.beginPath();
  for (const x of [-size / 2, size / 2]) {
    context.moveTo(x, size);
    context.lineTo(x + size, 0);
  }
  context.stroke();
  return context.getImageData(0, 0, size, size);
}
