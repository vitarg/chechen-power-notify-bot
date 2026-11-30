const locality = /^(?:(?:г|с|ст|ст-ца|п|пос|пгт|х|аул|н\.?\s*п)\.\s*|(?:г|с|ст|ст-ца|х|п|пос|пгт|города?|село|села|селение|селения|станица|станицы|поселок|поселки|поселка|аул|хутор|населенные пункты)\s+)/u;
const street = /(?:^|\s)(?:ул\.|улиц[аые]\s|пер\.|переулок\s|пр\.|проспект\s|мкр\.|микрорайон\s)/u;
const restriction = /(?:^|[\s,(])(?:кроме|исключая|за исключением)\s/u;
const district = /\s+(?:муниципальн[а-я]+\s+)?(?:район|р-н)(?:а|е|ов|ах|ы)?$/u;

function fold(text) {
  return text.toLowerCase().replaceAll('ё', 'е').replace(/[‐‑‒–—]/gu, '-')
    .replace(/\s*-\s*/gu, '-').replace(/\s+/gu, ' ').trim();
}

function districtStem(value) {
  return value.replace(district, '').replace(/(?:ий|ый|ой|ого|ом|ему|ому)$/u, '');
}

// These are point markers for named places, including partially affected places.
// A district heading alone cannot identify a settlement or its outage boundary.
export function noticePlaces(title, features) {
  if (!title) return [];
  const byName = new Map();
  for (const feature of features) {
    if (feature.geometry?.type !== 'Point') continue;
    const {name, aliases = []} = feature.properties;
    for (const alias of new Set([name, ...aliases].filter(Boolean).map(fold))) {
      if (!byName.has(alias)) byName.set(alias, []);
      byName.get(alias).push(feature);
    }
  }

  const found = new Set();
  for (const clause of title.split(/[;\n]/u)) {
    const included = fold(clause).split(restriction, 1)[0];
    let districts = [];
    let afterDistrict = false;
    for (const part of included.split(':')) {
      const fragment = part.trim();
      if (district.test(fragment)) {
        districts = fragment.replace(district, '').split(/\s*,\s*|\s+и\s+/u).map(districtStem);
        afterDistrict = true;
        continue;
      }
      let inList = afterDistrict;
      afterDistrict = false;
      for (const raw of fragment.split(/\s*,\s*|\s+и\s+/u)) {
        const item = raw.trim().replace(/^(?:частично|часть|полностью|целиком)\s+/u, '');
        const streetIndex = item.search(street);
        const namePart = (streetIndex < 0 ? item : item.slice(0, streetIndex)).trim();
        const typed = locality.test(namePart);
        const name = namePart.replace(locality, '').replace(/\s*\(частично\)$|\.$/u, '').trim();
        const matches = byName.get(name);
        if (matches && (typed || inList || name === included)) {
          const candidates = matches.filter(({properties}) => !districts.length || !properties.district ||
            districts.includes(districtStem(fold(properties.district))));
          if (candidates.length === 1) found.add(candidates[0]);
        }
        inList = streetIndex < 0 && (typed || (inList && Boolean(matches)));
      }
    }
  }
  return [...found];
}
