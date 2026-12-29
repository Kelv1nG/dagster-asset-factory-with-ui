export const PERIOD_TYPES = [
  ['daily', 'Daily'], ['monthly', 'Monthly'], ['quarterly', 'Quarterly'], ['annual', 'Annual'],
];

export function lastCompletedPeriod(type, today = new Date()) {
  const year = today.getFullYear();
  const month = today.getMonth();
  if (type === 'annual') return String(year - 1);
  if (type === 'quarterly') {
    const quarter = Math.floor(month / 3);
    return quarter === 0 ? `${year - 1}-Q4` : `${year}-Q${quarter}`;
  }
  // Day zero is the last day of the previous month, even at year-end.
  const end = new Date(year, month, type === 'daily' ? today.getDate() - 1 : 0);
  const key = `${end.getFullYear()}-${String(end.getMonth() + 1).padStart(2, '0')}`;
  return type === 'daily' ? `${key}-${String(end.getDate()).padStart(2, '0')}` : key;
}

export function periodFor(type, key = null) {
  // Only annual partitions go back to 2025.
  if (!key || (key === '2025' && type !== 'annual')) return lastCompletedPeriod(type);
  const year = key.slice(0, 4);
  const month = key.length === 4 ? 1 : key[5] === 'Q'
    ? (Number(key[6]) - 1) * 3 + 1 : Number(key.slice(5, 7));
  const monthly = `${year}-${String(month).padStart(2, '0')}`;
  switch (type) {
    case 'daily': return key.length === 10 ? key : `${monthly}-01`;
    case 'quarterly': return `${year}-Q${Math.ceil(month / 3)}`;
    case 'annual': return year;
    default: return monthly;
  }
}

export function calendarPeriodOptions(type, today = new Date()) {
  const values = [];
  const firstYear = type === 'annual' ? 2025 : 2026;
  for (let year = today.getFullYear(); year >= firstYear; year--) {
    if (type === 'annual') values.push(String(year));
    else {
      const latest = year === today.getFullYear() ? Math.ceil((today.getMonth() + 1) / 3) : 4;
      for (let quarter = latest; quarter >= 1; quarter--) {
        values.push(`${year}-Q${quarter}`);
      }
    }
  }
  return values;
}
