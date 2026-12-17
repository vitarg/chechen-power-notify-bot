import basemap from './geo/basemap.json' with {type: 'json'};
import republic from './geo/chechnya.json' with {type: 'json'};
import towns from './geo/towns.json' with {type: 'json'};
import settlements from './geo/settlements.json' with {type: 'json'};
import municipalities from './geo/municipal-districts.json' with {type: 'json'};
import districts from './geo/districts.json' with {type: 'json'};

const VILLAGE_ZOOM = 11;
const SMALL_PLACE_ZOOM = 13;
const STREET_DETAIL_ZOOM = 14;
const COMPACT_STREET_ZOOM = 16;

export const visibleSettlements = ['any',
  ['>=', ['zoom'], SMALL_PLACE_ZOOM],
  ['all', ['>=', ['zoom'], VILLAGE_ZOOM],
    ['match', ['coalesce', ['get', 'registeredType'], ['get', 'kind']],
      ['село', 'станица', 'village'], true, false]]
];

const baseLayer = {source: 'grozny', 'source-layer': 'basemap'};
const themed = (light, dark) => ['case', ['==', ['global-state', 'theme'], 'dark'], dark, light];
const scale = (at10, at12, at14) => ['interpolate', ['linear'], ['zoom'], 10, at10, 12, at12, 14, at14];
const isKind = kind => ['==', ['get', 'kind'], kind];
const land = themed('#eeeae0', '#222a2e');
const ink = themed('#464641', '#d4d9d9');
const waterInk = themed('#496f7b', '#99c7d6');
const regionalName = ['coalesce', ['get', 'name:ru'], ['get', 'name']];
const streetTypes = [['улица', 'ул.'], ['переулок', 'пер.']];
const namedStreets = ['all', ['!=', ['coalesce', regionalName, ''], ''],
  ['match', ['get', 'class'],
    ['tertiary', 'minor'], true,
    'path', ['==', ['get', 'subclass'], 'pedestrian'],
    'service', ['>=', ['zoom'], COMPACT_STREET_ZOOM],
    false]];
const streetLabelLayout = {
  'symbol-placement': 'line', 'symbol-spacing': 260,
  'text-font': ['Arial', 'sans-serif'],
  'text-size': ['interpolate', ['linear'], ['zoom'], STREET_DETAIL_ZOOM, 11, COMPACT_STREET_ZOOM, 12, 18, 13],
  'text-offset': [0, -0.75], 'text-padding': 3
};
const streetLabelPaint = {'text-color': themed('#736b5a', '#a8afb0'), 'text-halo-color': land, 'text-halo-width': 1.6};
const settlementNames = ['literal', [...new Set(settlements.features.flatMap(({properties}) =>
  [properties.name, properties.registeredName, ...(properties.aliases ?? [])].filter(Boolean)))].sort()];
const backgroundPlace = name => ['!', ['all', ['in', name, settlementNames], ['within', republic.geometry]]];
const isCapital = ['==', ['get', 'name'], 'Грозный'];
const visibleTowns = ['any', ['<', ['get', 'priority'], 2], ['>=', ['zoom'], VILLAGE_ZOOM]];
const streetOverview = ['==', ['global-state', 'streetOverview'], true];
const townAnchors = ['literal', ['bottom', [0, -0.5], 'top', [0, 0.5], 'left', [0.5, 0], 'right', [-0.5, 0],
  'top-left', [0.35, 0.35], 'bottom-right', [-0.35, -0.35], 'top-right', [-0.35, 0.35], 'bottom-left', [0.35, -0.35]]];
const noticeColor = themed('#d4243e', '#ff4d66');
const streetWidth = scale(['case', streetOverview, 4, 1.5], 3, 4.5);
const estimatedStreet = ['==', ['get', 'estimated'], true];
const noticeTint = themed('#d4243e', '#e1243e');
const partialLineColor = themed('#f19a04', '#bd7800');
const partialTint = themed('#866a04', '#462d01');
const desktop = ['==', ['global-state', 'desktop'], true];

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

function compactStreetName(name) {
  return ['let', 'name', name, ['case', ...streetTypes.flatMap(([type, abbreviation]) => {
    const index = ['index-of', ` ${type} `, ['concat', ' ', ['downcase', ['var', 'name']], ' ']];
    return [['>=', index, 0], ['concat', ['slice', ['var', 'name'], 0, index], abbreviation,
      ['slice', ['var', 'name'], ['+', index, type.length]]]];
  }), ['var', 'name']]];
}

export function createMapStyle(theme, baseUrl) {
  const [west, south, east, north] = basemap.bounds;
  return {
    version: 8,
    state: {theme: {default: theme}, desktop: {default: false}, streetOverview: {default: false}},
    transition: {duration: 0, delay: 0},
    sources: {
      region: {
        type: 'vector', tiles: [baseUrl + basemap.tilePath], bounds: basemap.regionTileBounds,
        minzoom: basemap.regionMinZoom, maxzoom: basemap.regionTileZoom, attribution: basemap.attribution
      },
      republic: {type: 'geojson', data: republic},
      towns: {type: 'geojson', data: towns},
      municipalities: {type: 'geojson', data: municipalities, tolerance: 0.3},
      'city-districts': {type: 'geojson', data: districts},
      'picked-district': {type: 'geojson', data: {type: 'FeatureCollection', features: []}, tolerance: 0},
      'district-notices': {type: 'geojson', data: {type: 'FeatureCollection', features: []}, tolerance: 0},
      'district-notice-labels': {type: 'geojson', data: {type: 'FeatureCollection', features: []}},
      'notice-streets': {type: 'geojson', data: {type: 'FeatureCollection', features: []}, tolerance: 0},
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
        filter: ['all', ['any',
          ['match', ['get', 'class'], ['city', 'town'], true, false],
          ['all', ['==', ['get', 'class'], 'village'], ['>=', ['zoom'], VILLAGE_ZOOM]]],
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
      line('major', themed('#b9a98c', ['case', desktop, '#887f6d', '#839094']), scale(1.22, 2.6, 5.4)),
      {
        id: 'municipal-boundaries', type: 'line', source: 'municipalities', maxzoom: 12,
        paint: {'line-color': themed('#837e6a', '#a4afa5'), 'line-width': 0.9, 'line-opacity': 0.7}
      },
      {
        id: 'municipal-district-hit', type: 'fill', source: 'municipalities',
        paint: {'fill-opacity': 0}
      },
      {
        id: 'city-district-boundaries', type: 'line', source: 'city-districts', minzoom: 9,
        paint: {'line-color': themed('#837e6a', '#86938e'), 'line-width': 0.8, 'line-opacity': ['case', desktop, 0.52, 0]}
      },
      {
        id: 'city-district-hit', type: 'fill', source: 'city-districts', minzoom: 9,
        paint: {'fill-opacity': 0}
      },
      {
        id: 'picked-district-fill', type: 'fill', source: 'picked-district',
        paint: {'fill-color': themed('#464641', '#d4d9d9'), 'fill-opacity': themed(0.08, 0.12)}
      },
      {
        id: 'picked-district-outline', type: 'line', source: 'picked-district',
        layout: {'line-join': 'round', 'line-cap': 'round'},
        paint: {'line-color': themed('#464641', '#e8eceb'), 'line-width': 1.8, 'line-opacity': 0.85}
      },
      {
        id: 'district-notice-fill', type: 'fill', source: 'district-notices', filter: ['==', ['get', 'full'], true],
        paint: {'fill-color': noticeTint, 'fill-opacity': ['case', ['get', 'selected'], themed(0.141, 0.128), themed(0.11, 0.1)]}
      },
      {
        id: 'district-notice-glow', type: 'fill', source: 'district-notices',
        filter: ['==', ['get', 'full'], true],
        paint: {'fill-pattern': 'outage-dots-full', 'fill-opacity': ['case', ['get', 'selected'], themed(0.94, 0.68), themed(0.827, 0.598)]}
      },
      {
        id: 'district-notice-partial-tint', type: 'fill', source: 'district-notices', filter: ['==', ['get', 'partial'], true],
        paint: {'fill-color': partialTint, 'fill-opacity': ['case', ['get', 'selected'], 0.077, 0.06]}
      },
      {
        id: 'district-notice-hatch', type: 'fill', source: 'district-notices', filter: ['==', ['get', 'partial'], true],
        paint: {
          'fill-pattern': 'outage-dots-partial',
          'fill-opacity': ['case', ['get', 'selected'], themed(0.9, 0.92), themed(0.792, 0.81)]
        }
      },
      {
        id: 'district-notice-outline', type: 'line', source: 'district-notices',
        filter: ['!=', ['get', 'partial'], true],
        layout: {'line-join': 'round', 'line-cap': 'round'},
        paint: {'line-color': noticeColor, 'line-width': ['case', ['get', 'selected'], 1.62, 1.2], 'line-opacity': 1}
      },
      {
        id: 'district-notice-outline-partial', type: 'line', source: 'district-notices',
        filter: ['==', ['get', 'partial'], true],
        layout: {'line-join': 'round', 'line-cap': 'round'},
        paint: {'line-color': partialLineColor, 'line-width': ['case', ['get', 'selected'], 1.62, 1.2], 'line-dasharray': [3.2, 2.6], 'line-opacity': 0.9}
      },
      {
        id: 'district-notice-hit', type: 'fill', source: 'district-notices',
        paint: {'fill-opacity': 0}
      },
      {
        id: 'notice-street-casing', type: 'line', source: 'notice-streets',
        filter: ['!', estimatedStreet],
        layout: {'line-cap': 'round', 'line-join': 'round'},
        paint: {'line-color': land, 'line-width': scale(['case', streetOverview, 6, 3], 5, 7)}
      },
      {
        id: 'notice-street-estimates', type: 'line', source: 'notice-streets',
        filter: estimatedStreet,
        layout: {'line-cap': 'round', 'line-join': 'round'},
        paint: {'line-color': noticeColor, 'line-width': streetWidth, 'line-dasharray': [2, 1.5]}
      },
      {
        id: 'notice-street-lines', type: 'line', source: 'notice-streets',
        filter: ['!', estimatedStreet],
        layout: {'line-cap': 'round', 'line-join': 'round'},
        paint: {'line-color': noticeColor, 'line-width': streetWidth}
      },
      {
        id: 'notice-street-names', type: 'symbol', source: 'notice-streets', minzoom: 13,
        layout: {'text-field': ['get', 'name'], 'symbol-placement': 'line', 'text-font': ['Arial', 'sans-serif'],
          'text-size': 12, 'text-offset': [0, -0.75]},
        paint: {'text-color': ink, 'text-halo-color': land, 'text-halo-width': 1.6}
      },
      label('road-label', 11, themed('#716951', '#a9ada6'), {
        minzoom: 12.4,
        layout: {'symbol-placement': 'line', 'symbol-spacing': 300, 'text-offset': [0, -0.65]}
      }),
      label('other-place', 12, ink, {minzoom: SMALL_PLACE_ZOOM}),
      label('street-point', 10.5, themed('#736b5a', '#a8afb0'), {minzoom: 10.85, maxzoom: 12.4}),
      label('lake-label', 11, waterInk, {minzoom: 11.35, layout: {'text-max-width': 10}}),
      label('district-place', 12, ink, {minzoom: SMALL_PLACE_ZOOM}),
      label('river-label', scale(11, 12, 14), waterInk),
      label('place', scale(11.5, 13.5, 15), ink, {minzoom: VILLAGE_ZOOM}),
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
          // At regional zooms the city name can cover an entire group of outage streets.
          'text-variable-anchor-offset': ['step', ['zoom'],
            ['case', ['all', streetOverview, isCapital],
              ['literal', ['bottom-left', [0.5, -0.5], 'top-left', [0.5, 0.5], 'top', [0, 0.5]]], townAnchors],
            10, townAnchors],
          'text-padding': 2, 'text-max-width': 14
        },
        paint: {'text-color': ink, 'text-halo-color': land, 'text-halo-width': 1.6}
      },
      {
        id: 'district-notice-names', type: 'symbol', source: 'district-notice-labels', maxzoom: 11,
        layout: {'text-field': ['get', 'name'], 'text-font': ['Arial Bold', 'Arial', 'sans-serif'],
          'text-size': 12, 'text-max-width': 10, 'text-padding': 2,
          'symbol-sort-key': ['case', ['get', 'selected'], 0, 1],
          'text-variable-anchor': ['center', 'top', 'bottom', 'left', 'right'], 'text-radial-offset': 0.4},
        paint: {'text-color': themed('#9f1b2f', '#ff9aa8'), 'text-halo-color': land, 'text-halo-width': 2}
      }
    ]
  };
}

export function installStreetDetail(map) {
  function showDetail() {
    if (map.getZoom() < STREET_DETAIL_ZOOM) return;
    map.off('zoom', showDetail);
    map.addSource('buildings', {type: 'vector', url: 'https://tiles.openfreemap.org/planet'});
    map.addLayer({
      id: 'buildings', type: 'fill', source: 'buildings', 'source-layer': 'building', minzoom: STREET_DETAIL_ZOOM,
      paint: {
        'fill-color': themed('#ccbdad', '#455259'),
        'fill-outline-color': themed('#a49381', '#68767c')
      }
    }, 'minor');
    map.addLayer({
      id: 'detail-street-names', type: 'symbol', source: 'buildings',
      'source-layer': 'transportation_name', minzoom: STREET_DETAIL_ZOOM,
      filter: namedStreets,
      layout: {
        ...streetLabelLayout,
        'symbol-sort-key': ['match', ['get', 'class'], 'tertiary', 0, 'minor', 1, 2],
        'text-field': ['step', ['zoom'], regionalName, COMPACT_STREET_ZOOM, compactStreetName(regionalName)]
      },
      paint: streetLabelPaint
    }, 'notice-street-names');

    function showCityStreetNames() {
      if (map.getZoom() < COMPACT_STREET_ZOOM) return;
      const {lng, lat} = map.getCenter();
      const [west, south, east, north] = basemap.detailBounds;
      if (lng < west || lng > east || lat < south || lat > north) return;
      map.off('moveend', showCityStreetNames);
      void addCityStreetNames(map);
    }
    map.on('moveend', showCityStreetNames);
    showCityStreetNames();
  }
  map.on('zoom', showDetail);
  showDetail();
}

async function addCityStreetNames(map) {
  let removed = false;
  function onRemove() { removed = true; }
  map.once('remove', onRemove);
  let catalog;
  try {
    catalog = (await import('../../app/data/grozny_streets.json', {with: {type: 'json'}})).default;
  } catch (error) {
    if (!removed) console.warn('Could not load Grozny street names', error);
    return;
  } finally {
    if (!removed) map.off('remove', onRemove);
  }
  if (removed) return;

  const features = catalog.streets.filter(({name}) => /(?:^| )(?:улица|переулок)(?: |$)/i.test(name))
    .map(({name, lines}) => ({
      type: 'Feature', properties: {name}, geometry: {type: 'MultiLineString', coordinates: lines}
    }));
  map.addSource('grozny-street-names', {
    type: 'geojson', data: {type: 'FeatureCollection', features}, attribution: catalog.attribution
  });
  map.addLayer({
    id: 'grozny-street-names', type: 'symbol', source: 'grozny-street-names', minzoom: COMPACT_STREET_ZOOM,
    layout: {...streetLabelLayout, 'text-field': compactStreetName(['get', 'name'])}, paint: streetLabelPaint
  }, 'detail-street-names');

  const names = ['literal', [...new Set(features.map(feature => feature.properties.name))]];
  const city = {type: 'MultiPolygon', coordinates: districts.features.map(district => district.geometry.coordinates)};
  map.setFilter('detail-street-names', ['all', namedStreets, ['!', ['all',
    ['>=', ['zoom'], COMPACT_STREET_ZOOM], ['in', regionalName, names], ['<', ['distance', city], 1]
  ]]]);
}
