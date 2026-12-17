export function noticeSelection(notices, selectedId) {
  const selected = notices.findIndex(item => item.id === selectedId);
  // The card always needs an index, even when the map shows the entire day.
  return {index: Math.max(0, selected), selectedId: notices[selected]?.id};
}

export function mapStreets(notices, current) {
  return (current ? [current] : notices)
    .flatMap(item => item.streets ?? [])
    .map(row => row.feature).filter(Boolean);
}

export function extendNoticeBounds(bounds, features) {
  for (const feature of features) {
    bounds.extend(feature.geometry.type === 'Point' ? feature.geometry.coordinates : feature.bbox);
  }
  return bounds;
}
