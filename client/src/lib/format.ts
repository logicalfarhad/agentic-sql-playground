import type { Cell, Row } from './api';

const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });
const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 });

// Ids and years are names, not amounts: 2025, never 2,025.
const isLabelColumn = (column: string) => /(^|_)(id|year|yr|zip|postal_code|phone)$/i.test(column);
const ISO_DATE = /^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}|$)/;

export const isNumeric = (rows: Row[], column: string) =>
  rows.some((r) => typeof r[column] === 'number') &&
  rows.every((r) => r[column] === null || typeof r[column] === 'number');

export const isTemporal = (rows: Row[], column: string) =>
  /(^|_)(date|month|year|day|week|quarter)/i.test(column) ||
  rows.every((r) => typeof r[column] === 'string' && ISO_DATE.test(r[column] as string));

/** A column that can be summed or compared, not an id or a year. */
export const isMeasure = (rows: Row[], column: string) => isNumeric(rows, column) && !isLabelColumn(column);

export function formatCell(value: Cell | undefined, column = ''): string {
  if (value === null || value === undefined) return '–';
  if (typeof value === 'number') return isLabelColumn(column) ? String(value) : number.format(value);
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'object') return JSON.stringify(value);
  if (ISO_DATE.test(value)) {
    // Cut the string instead of parsing it: a Date would shift it to the reader's time zone.
    const [date, time = ''] = value.split(/[T ]/);
    const clock = time.slice(0, 5);
    const hasTime = clock && clock !== '00:00';
    if (!hasTime && /year/i.test(column) && date.endsWith('-01-01')) return date.slice(0, 4);
    if (!hasTime && /month/i.test(column) && date.endsWith('-01')) return date.slice(0, 7);
    return hasTime ? `${date} ${clock}` : date;
  }
  return value;
}

export const formatTick = (value: number) => (Math.abs(value) >= 10_000 ? compact.format(value) : number.format(value));

/** total_revenue -> Total revenue */
export const humanize = (column: string) => {
  const text = column.replace(/_/g, ' ').trim().replace(/\bid\b/gi, 'ID');
  return text.charAt(0).toUpperCase() + text.slice(1);
};

export const formatSeconds = (s: number) => (s < 60 ? `${s < 10 ? s.toFixed(1) : Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`);
