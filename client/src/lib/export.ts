import type { Cell, Row } from './api';
import { formatCell } from './format';

const text = (v: Cell | undefined) => (v === null || v === undefined ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v));

// A text such as "=1+1" would run as a formula in a spreadsheet.
const defuse = (s: string) => (/^([=@\t\r]|[+-](?![\d.]))/.test(s) ? `'${s}` : s);

/** Raw values, so a spreadsheet can calculate with them. */
export function toCsv(rows: Row[]) {
  const columns = Object.keys(rows[0] ?? {});
  const cell = (v: Cell | undefined) => {
    const s = typeof v === 'string' ? defuse(v) : text(v);
    return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [columns.map(cell), ...rows.map((r) => columns.map((c) => cell(r[c])))].map((line) => line.join(',')).join('\r\n');
}

/** Tab-separated: pastes into a spreadsheet as cells. */
export function toTsv(rows: Row[]) {
  const columns = Object.keys(rows[0] ?? {});
  const clean = (s: string) => s.replace(/[\t\r\n]+/g, ' ');
  return [columns, ...rows.map((r) => columns.map((c) => (typeof r[c] === 'number' ? String(r[c]) : r[c] === null ? '' : defuse(formatCell(r[c], c)))))]
    .map((line) => line.map(clean).join('\t')).join('\n');
}

export const fileName = (title: string, extension: string) =>
  `${title.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60).replace(/-$/, '') || 'result'}.${extension}`;

export function download(content: BlobPart, type: string, name: string) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

const STYLES = ['fill', 'fill-opacity', 'stroke', 'stroke-width', 'stroke-linecap', 'stroke-dasharray', 'opacity', 'font-size', 'font-weight', 'text-anchor'];
const FONT = 'system-ui, sans-serif'; // an SVG drawn as an image cannot use the page's fonts

/** Draws a chart's <figure> (title, SVG, legend) in the colours of the current theme. */
export async function chartToPng(figure: HTMLElement): Promise<Blob> {
  const svg = figure.querySelector<SVGSVGElement>('svg.recharts-surface');
  if (!svg) throw new Error('no chart');
  const { width, height } = svg.getBoundingClientRect();
  const copy = svg.cloneNode(true) as SVGSVGElement;
  const originals = [svg, ...svg.querySelectorAll<SVGElement>('*')];
  [copy, ...copy.querySelectorAll<SVGElement>('*')].forEach((node, i) => {
    // The colours are CSS variables, which mean nothing outside the page.
    const style = getComputedStyle(originals[i]);
    for (const name of STYLES) node.style.setProperty(name, style.getPropertyValue(name));
    node.style.fontFamily = FONT;
  });
  copy.querySelectorAll('.recharts-tooltip-cursor, .recharts-active-dot').forEach((n) => n.remove());
  copy.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
  copy.setAttribute('width', String(width));
  copy.setAttribute('height', String(height));

  const image = new Image();
  image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(copy))}`;
  await image.decode();

  const legend = [...figure.querySelectorAll('li')].map((li) => ({
    color: getComputedStyle(li.firstElementChild!).backgroundColor,
    label: [...li.children].slice(1).map((c) => c.textContent).join('  '),
  }));
  const [pad, head, row, scale] = [24, 36, 22, 2];
  const canvas = document.createElement('canvas');
  canvas.width = (width + pad * 2) * scale;
  canvas.height = (height + pad * 2 + head + legend.length * row) * scale;
  const c = canvas.getContext('2d')!;
  c.scale(scale, scale);
  const root = getComputedStyle(document.documentElement);
  c.fillStyle = root.getPropertyValue('--card');
  c.fillRect(0, 0, canvas.width, canvas.height);
  c.fillStyle = root.getPropertyValue('--foreground');
  c.font = `600 15px ${FONT}`;
  c.fillText(figure.querySelector('figcaption')?.textContent ?? '', pad, pad + 14, width);
  c.drawImage(image, pad, pad + head, width, height);
  c.font = `13px ${FONT}`;
  legend.forEach(({ color, label }, i) => {
    const y = pad + head + height + i * row + 14;
    c.fillStyle = color;
    c.fillRect(pad, y - 9, 10, 10);
    c.fillStyle = root.getPropertyValue('--foreground');
    c.fillText(label, pad + 18, y, width - 18);
  });
  return new Promise((ok, fail) => canvas.toBlob((b) => (b ? ok(b) : fail(new Error('no image'))), 'image/png'));
}
