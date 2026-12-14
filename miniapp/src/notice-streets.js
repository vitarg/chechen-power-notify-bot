import districts from './geo/districts.json' with {type: 'json'};

const districtNames = new Map(districts.features.map(area => [area.id, area.properties.name]));
const kindNames = {street: 'ул.', lane: 'пер.', avenue: 'просп.', highway: 'ш.', boulevard: 'б-р', passage: 'проезд'};

function lineFeature(street, label) {
  if (typeof street.restricted !== 'boolean') return null;
  const geometry = street.restricted ? street.sectionGeometry : street.geometry;
  if (geometry?.type !== 'MultiLineString' ||
      !Array.isArray(geometry.coordinates) || !geometry.coordinates.length) return null;
  const bbox = [Infinity, Infinity, -Infinity, -Infinity];
  for (const line of geometry.coordinates) {
    if (!Array.isArray(line) || line.length < 2) return null;
    for (const point of line) {
      if (!Array.isArray(point)) return null;
      const [x, y] = point;
      if (!Number.isFinite(x) || !Number.isFinite(y) || Math.abs(x) > 180 || Math.abs(y) > 90) return null;
      bbox[0] = Math.min(bbox[0], x);
      bbox[1] = Math.min(bbox[1], y);
      bbox[2] = Math.max(bbox[2], x);
      bbox[3] = Math.max(bbox[3], y);
    }
  }
  return {
    type: 'Feature',
    properties: {
      name: label,
      bareName: street.catalogName || street.name.trim(),
      districtId: street.districtId || '',
      roadKind: street.kind || '',
    },
    bbox,
    geometry,
  };
}

export function readNoticeStreets(values) {
  if (!Array.isArray(values)) return [];
  return values.filter(street => typeof street?.name === 'string' && street.name.trim()).map(street => {
    const label = [kindNames[street.kind], street.name.trim()].filter(Boolean).join(' ');
    const district = districtNames.get(street.districtId);
    const description = [district, typeof street.detail === 'string' && street.detail].filter(Boolean).join(' · ');
    return {label, description, feature: lineFeature(street, label)};
  });
}

export function renderStreetList(details, item, focusStreet) {
  const rows = item.streets ?? [];
  details.hidden = !rows.length;
  if (details.dataset.noticeId !== item.id) details.open = false;
  details.dataset.noticeId = item.id;
  if (!rows.length) return;
  details.querySelector('summary').textContent = 'Улицы в объявлении (' + rows.length + ')';
  const content = details.querySelector('div');
  content.replaceChildren();
  for (const mapped of [true, false]) {
    const streets = rows.filter(street => Boolean(street.feature) === mapped);
    if (!streets.length) continue;
    const heading = document.createElement('h3');
    heading.textContent = mapped ? 'Найдены на карте' : 'Место на карте не уточнено';
    const list = document.createElement('ul');
    for (const street of streets) {
      const li = document.createElement('li');
      if (mapped && focusStreet) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = street.label;
        button.setAttribute('aria-label', 'Показать на карте: ' + [street.label, street.description].filter(Boolean).join(', '));
        button.addEventListener('click', () => focusStreet(street.feature));
        li.append(button);
      } else {
        li.textContent = street.label;
      }
      if (street.description) {
        const detail = document.createElement('small');
        detail.textContent = street.description;
        li.append(detail);
      }
      list.append(li);
    }
    content.append(heading, list);
  }
}
