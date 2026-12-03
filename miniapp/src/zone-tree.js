export function buildZoneTree(zones) {
  if (!Array.isArray(zones) || !zones.length) {
    return {territories: [], byId: new Map(), cityDistrictsById: new Map(), otherZones: []};
  }

  const byGroup = new Map();
  const otherZones = [];
  for (const zone of zones) {
    if (zone.groupId) {
      if (!byGroup.has(zone.groupId)) byGroup.set(zone.groupId, []);
      byGroup.get(zone.groupId).push(zone);
    } else if ((zone.kind || 'zone') === 'zone') {
      otherZones.push(zone);
    }
  }

  const territories = [];
  const byId = new Map();
  const cityDistrictsById = new Map();

  const groznyGroup = byGroup.get('грозный') || [];
  if (groznyGroup.length) {
    const primaryZone = groznyGroup.find(item => item.kind === 'settlement' && item.name === 'Грозный') ?? null;
    const rawDistricts = groznyGroup
      .filter(item => item.kind === 'district' && item.mapId)
      .sort((a, b) => a.name.localeCompare(b.name, 'ru'));
    const cityDistricts = rawDistricts.map(district => {
      const streets = (byGroup.get(district.mapId) || [])
        .filter(item => item.kind === 'street')
        .sort((a, b) => a.name.localeCompare(b.name, 'ru'));
      const node = {id: district.mapId, name: district.name, zone: district, streets};
      cityDistrictsById.set(node.id, node);
      return node;
    });
    const suburbs = groznyGroup
      .filter(item => item.kind === 'settlement' && item !== primaryZone)
      .sort((a, b) => a.name.localeCompare(b.name, 'ru'));
    const streetCount = cityDistricts.reduce((sum, item) => sum + item.streets.length, 0);
    const grozny = {
      id: 'грозный',
      name: 'Грозный',
      kind: 'city',
      detail: `${cityDistricts.length} р-нов · ${suburbs.length} пригородов · ${streetCount} ул.`,
      primaryZone,
      cityDistricts,
      settlements: suburbs,
      streetCount,
    };
    territories.push(grozny);
    byId.set(grozny.id, grozny);
  }

  const argunGroup = (byGroup.get('аргун') || []).filter(item => item.kind === 'settlement');
  if (argunGroup.length) {
    const primaryZone = argunGroup.find(item => item.name === 'Аргун') ?? null;
    const rest = argunGroup
      .filter(item => item !== primaryZone)
      .sort((a, b) => a.name.localeCompare(b.name, 'ru'));
    const argun = {
      id: 'аргун',
      name: 'Городской округ Аргун',
      kind: 'city',
      detail: `${argunGroup.length} нас. пункта`,
      primaryZone,
      cityDistricts: [],
      settlements: rest,
      streetCount: 0,
    };
    territories.push(argun);
    byId.set(argun.id, argun);
  }

  const municipalDistricts = zones
    .filter(item => item.kind === 'district' && item.groupId && item.groupId !== 'грозный')
    .sort((a, b) => a.name.localeCompare(b.name, 'ru'));
  for (const district of municipalDistricts) {
    const settlements = (byGroup.get(district.groupId) || [])
      .filter(item => item.kind === 'settlement')
      .sort((a, b) => a.name.localeCompare(b.name, 'ru'));
    const node = {
      id: district.groupId,
      name: district.name,
      kind: 'municipal',
      detail: `${settlements.length} нас. пунктов`,
      primaryZone: district,
      cityDistricts: [],
      settlements,
      streetCount: 0,
    };
    territories.push(node);
    byId.set(node.id, node);
  }

  return {territories, byId, cityDistrictsById, otherZones};
}
