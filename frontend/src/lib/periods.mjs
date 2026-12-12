export const PERIOD_TYPES = [
  ['daily', 'Daily'], ['monthly', 'Monthly'], ['quarterly', 'Quarterly'], ['annual', 'Annual'],
];

export function periodFor(type, key) {
  const year = key.slice(0, 4);
  const month = key.length === 4 ? 1 : key[5] === 'Q'
    ? (Number(key[6]) - 1) * 3 + 1 : Number(key.slice(5, 7));
  const monthly = `${year}-${String(month).padStart(2, '0')}`;
  switch (type) {
    case 'daily': return key.length === 10 ? key : `${monthly < '2026-10' ? '2026-10' : monthly}-01`;
    case 'quarterly': return `${year}-Q${year === '2026' ? 4 : Math.ceil(month / 3)}`;
    case 'annual': return year;
    default: return monthly < '2026-10' ? '2026-10' : monthly;
  }
}

export function calendarPeriodOptions(type, today = new Date()) {
  const values = [];
  for (let year = today.getFullYear(); year >= 2026; year--) {
    if (type === 'annual') values.push(String(year));
    else {
      const latest = year === today.getFullYear() ? Math.ceil((today.getMonth() + 1) / 3) : 4;
      for (let quarter = latest; quarter >= (year === 2026 ? 4 : 1); quarter--) {
        values.push(`${year}-Q${quarter}`);
      }
    }
  }
  return values;
}
