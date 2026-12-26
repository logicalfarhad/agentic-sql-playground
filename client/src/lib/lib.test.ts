import { chartDefaults } from '@/components/result-chart';
import { fileName, toCsv, toTsv } from './export';
import { formatCell, humanize, isMeasure } from './format';
import { formatSql, tokenize } from './sql';

test('cells: amounts are grouped, ids and years are not, dates keep their day', () => {
  expect(formatCell(26254.84, 'revenue')).toBe('26,254.84');
  expect(formatCell(2025, 'year')).toBe('2025');
  expect(formatCell(12345, 'film_id')).toBe('12345');
  expect(formatCell('2025-01-01T00:00:00Z', 'month')).toBe('2025-01');
  expect(formatCell('2022-01-01T00:00:00+00:00', 'year')).toBe('2022');
  expect(formatCell('2025-03-04T09:30:00Z', 'paid_at')).toBe('2025-03-04 09:30');
  expect(formatCell(null)).toBe('–');
  expect(humanize('total_revenue')).toBe('Total revenue');
  expect(humanize('store_id')).toBe('Store ID');
});

test('SQL: clauses get their own line, text in quotes and brackets is untouched', () => {
  const sql = "SELECT a, 'x from y' FROM t LEFT JOIN u ON t.id = u.id WHERE a IN (SELECT b FROM c) GROUP BY a ORDER BY 1 LIMIT 5";
  const out = formatSql(sql);
  expect(out.split('\n')).toEqual([
    "SELECT a, 'x from y'", 'FROM t', 'LEFT JOIN u ON t.id = u.id', 'WHERE a IN (SELECT b FROM c)', 'GROUP BY a', 'ORDER BY 1', 'LIMIT 5',
  ]);
  expect(out.replace(/\s+/g, ' ')).toBe(sql);
  expect(formatSql('SELECT 1 -- note FROM x')).toBe('SELECT 1 -- note FROM x');
  expect(tokenize(sql).map((t) => t.text).join('')).toBe(sql);
});

test('charts: agent spec wins, trends are lines, ids alone are not charted', () => {
  const months = [{ month: '2025-01-01', revenue: 5 }, { month: '2025-02-01', revenue: 7 }];
  expect(chartDefaults(months, null)).toEqual({ x: 'month', y: 'revenue', kind: 'line' });
  expect(chartDefaults(months, { chart_type: 'bar', x: 'month', y: 'revenue' })!.kind).toBe('bar');
  expect(chartDefaults([{ film_id: 1, title: 'A' }, { film_id: 2, title: 'B' }], null)).toBeNull();
  expect(chartDefaults([{ n: 1, x: 'a' }], null)).toBeNull();
  expect(isMeasure([{ store_id: 1 }], 'store_id')).toBe(false);
});

test('export: CSV keeps raw values, quotes what needs it and defuses formulas', () => {
  const rows = [{ name: 'Smith, "Jo"', revenue: 26254.84, note: null }, { name: '=HYPERLINK("x")', revenue: -5, note: '+49 30' }];
  expect(toCsv(rows)).toBe('name,revenue,note\r\n"Smith, ""Jo""",26254.84,\r\n"\'=HYPERLINK(""x"")",-5,+49 30');
  expect(toTsv([{ month: '2025-01-01T00:00:00Z', revenue: 1234.5 }])).toBe('month\trevenue\n2025-01\t1234.5');
  expect(fileName('Which films are rented the most? Top 10', 'csv')).toBe('which-films-are-rented-the-most-top-10.csv');
  expect(fileName('???', 'png')).toBe('result.png');
});
