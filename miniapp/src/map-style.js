import basemap from './geo/basemap.json' with {type: 'json'};

const baseLayer = {source: 'grozny', 'source-layer': 'basemap'};
const themed = (light, dark) => ['case', ['==', ['global-state', 'theme'], 'dark'], dark, light];
const scale = (at10, at12, at14) => ['interpolate', ['linear'], ['zoom'], 10, at10, 12, at12, 14, at14];
const isKind = kind => ['==', ['get', 'kind'], kind];
const land = themed('#eeeae0', '#222a2e');
const ink = themed('#464641', '#d4d9d9');
const waterInk = themed('#496f7b', '#99c7d6');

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
    ...baseLayer, id: kind + '-text', type: 'symbol', filter: isKind(kind), minzoom, maxzoom,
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
  return {
    version: 8,
    state: {theme: {default: theme}, selectedZone: {default: ''}},
    transition: {duration: 0, delay: 0},
    sources: {
      grozny: {
        type: 'vector', tiles: [baseUrl + basemap.tilePath], bounds: basemap.bounds,
        minzoom: basemap.tileZoom, maxzoom: basemap.tileZoom, attribution: basemap.attribution
      },
      buildings: {
        type: 'vector', tiles: [baseUrl + basemap.tilePath], bounds: basemap.buildingBounds,
        minzoom: basemap.buildingZoom, maxzoom: basemap.buildingZoom, attribution: basemap.attribution
      },
      outages: {type: 'geojson', data: {type: 'FeatureCollection', features: []}, tolerance: 0}
    },
    layers: [
      {id: 'land', type: 'background', paint: {'background-color': land}},
      area('residential', themed('#e8e3d7', '#2b3539')),
      area('green', themed('#d6dfc7', '#2e4239')),
      area('water', themed('#b4d0d7', '#415e69')),
      {
        id: 'building-footprints', type: 'fill', source: 'buildings', 'source-layer': 'building', minzoom: 14,
        paint: {
          'fill-color': themed('#d4cbbc', '#394348'),
          'fill-outline-color': themed('#b6ab98', '#546168')
        }
      },
      line('river', themed('#a6c5ce', '#405c69'), scale(1.15, 2.2, 4)),
      line('sunzha', themed('#84b4c9', '#4a7389'), scale(1.9, 3.8, 6)),
      line('minor', themed('#faf7ec', '#454f54'), scale(0.63, 1.25, 2.8)),
      line('tertiary', themed('#d3c8b1', '#556167'), scale(0.8, 1.65, 3.5)),
      line('secondary', themed('#c9bba1', '#69767a'), scale(1.02, 2.1, 4.4)),
      line('major', themed('#b9a98c', '#839094'), scale(1.22, 2.6, 5.4)),
      {
        id: 'outage-hatch', type: 'fill', source: 'outages',
        paint: {'fill-pattern': 'outage-stripes', 'fill-opacity': themed(0, 1)}
      },
      {
        id: 'outage-outline', type: 'line', source: 'outages',
        layout: {'line-join': 'round', 'line-cap': 'round'},
        paint: {
          'line-color': themed('#d75e42', '#ff8569'),
          'line-width': ['case', ['==', ['get', 'id'], ['global-state', 'selectedZone']], 2.4, 1.85]
        }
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
        ...baseLayer, id: 'city-center', type: 'circle', filter: isKind('city'),
        paint: {'circle-radius': 2.3, 'circle-color': ink, 'circle-stroke-color': land, 'circle-stroke-width': 1.2}
      },
      label('city', scale(17.5, 20, 23), themed('#303231', '#f4f6f6'), {
        layout: {'text-font': ['Arial Bold', 'Arial', 'sans-serif'], 'text-anchor': 'left', 'text-offset': [0.35, 0]}
      })
    ]
  };
}

// A power-of-two tile gives MapLibre a seamless, screen-sized pattern at every level of zoom.
export function hatchImage(color) {
  const canvas = document.createElement('canvas');
  const size = 32;
  canvas.width = canvas.height = size;
  const context = canvas.getContext('2d');
  context.strokeStyle = color;
  context.lineWidth = 1.75;
  context.beginPath();
  for (const x of [-size / 2, size / 2]) {
    context.moveTo(x, size);
    context.lineTo(x + size, 0);
  }
  context.stroke();
  return context.getImageData(0, 0, size, size);
}
