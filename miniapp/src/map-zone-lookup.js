const ROAD_WORDS = {
  street: 'улица',
  lane: 'переулок',
  avenue: 'проспект',
  highway: 'шоссе',
  boulevard: 'бульвар',
  passage: 'проезд',
};

function fold(value) {
  return String(value || '')
    .toLocaleLowerCase('ru')
    .replaceAll('ё', 'е')
    .replace(/[‐‑‒–—]+/gu, '-')
    .replace(/\s*-\s*/gu, '-')
    .replace(/\s+/gu, ' ')
    .trim();
}

function normalizeDistrictLabel(value) {
  const folded = fold(value);
  return folded === 'городской округ грозный' ? 'грозный' : folded;
}

/**
 * Matches a clicked map target (district, settlement, or Grozny street) against the
 * backend `/miniapp/api/zones` catalog entries without duplicating key hashes client-side.
 */
export function findCatalogZoneForMapTarget(target, zones) {
  if (!target || target.estimated || !Array.isArray(zones) || !zones.length) return null;

  if (target.kind === 'district') {
    const id = fold(target.id);
    const byId = zones.find(zone => zone.kind === 'district' && fold(zone.mapId) === id);
    if (byId) return byId;
    const name = fold(target.name);
    return zones.find(zone => (zone.kind === 'district' || !zone.kind) && fold(zone.name) === name) ?? null;
  }

  if (target.kind === 'settlement') {
    const name = fold(target.name);
    if (!name) return null;
    const district = target.district ? fold(target.district) : '';
    const normDistrict = normalizeDistrictLabel(target.district);

    if (district) {
      const homonymName = `${name} (${district})`;
      const homonym = zones.find(zone => zone.kind === 'settlement' && fold(zone.name) === homonymName);
      if (homonym) return homonym;
    }

    const exact = zones.filter(zone => zone.kind === 'settlement' && fold(zone.name) === name);
    if (exact.length === 1) return exact[0];
    if (exact.length > 1 && normDistrict) {
      const disambiguated = exact.find(zone => normalizeDistrictLabel(zone.subtitle) === normDistrict);
      if (disambiguated) return disambiguated;
    }

    return zones.find(zone => zone.kind === 'zone' && fold(zone.name) === name) ?? null;
  }

  if (target.kind === 'street') {
    const bareName = fold(target.bareName || target.name);
    const districtId = fold(target.districtId);
    const roadWord = ROAD_WORDS[target.roadKind] || '';
    if (!bareName) return null;

    const candidates = zones.filter(zone => {
      if (zone.kind !== 'street') return false;
      if (districtId && zone.mapId && fold(zone.mapId) !== districtId) return false;
      const aliases = Array.isArray(zone.aliases) ? zone.aliases.map(fold) : [];
      if (!aliases.includes(bareName)) return false;
      return !roadWord || fold(zone.name).includes(roadWord);
    });
    return candidates.length === 1 ? candidates[0] : null;
  }

  return null;
}
