// The catalog includes the district in the display name for streets and namesakes.
export function placeLabel(zone) {
  if (zone.kind === 'street') {
    const [street, district] = zone.name.split(' · ');
    return {
      name: street.replace(/^улица /u, 'ул. '),
      detail: district?.replace(/ р-н$/u, ' район') || zone.subtitle,
    };
  }
  const place = zone.kind === 'settlement' && zone.name.match(/^(.+) \((.+)\)$/u);
  if (place) return {name: place[1], detail: place[2]};
  return {name: zone.name, detail: zone.subtitle};
}

function fold(value) {
  return value.toLocaleLowerCase('ru').replaceAll('ё', 'е')
    .replace(/[.,()·\s‐‑‒–—-]+/gu, ' ').trim();
}

const PREFIX = /^(?:город|г|гор|село|с|поселок|пос|п|станица|ст|хутор|х|мкр|улица|ул|переулок|пер) /u;
const HOUSE = /\s+(?:(?:дом|д|№)\s*)?\d+[а-я]?(?:\/\d+)?$/u;

export function searchZones(zones, value) {
  const input = fold(value);
  const street = /(?:^| )(?:ул|улица) /u.test(input);
  const withoutHouse = input.replace(HOUSE, '');
  const house = input !== withoutHouse;
  const query = withoutHouse.replace(PREFIX, '').replace(/ р н(?= |$)/gu, ' район');
  const words = query.split(' ').filter(word => !['район', 'ул', 'улица', 'село', 'с'].includes(word));
  if (!query) return {items: [], house};
  const matches = [];
  for (const zone of zones) {
    if ((street || house) && zone.kind !== 'street') continue;
    const {name, detail} = placeLabel(zone);
    const names = [name, ...(zone.aliases || [])].map(s => fold(s).replace(PREFIX, ''));
    let rank;
    if (names.includes(query)) rank = 0;
    else if (names.some(s => s.startsWith(query))) rank = 1;
    else if (names.some(s => s.includes(query))) rank = 2;
    else {
      if (words.length < 2) continue;
      const context = fold([detail, zone.subtitle].filter(Boolean).join(' ')).split(' ');
      const local = words.filter(word => !context.includes(word));
      if (!local.length || !names.some(s => local.every(word => s.includes(word)))) continue;
      rank = 3;
    }
    matches.push({zone, rank});
  }
  matches.sort((a, b) => a.rank - b.rank);
  return {items: matches.map(match => match.zone), house};
}
