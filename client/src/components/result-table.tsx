import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, ChevronsUpDown, Search } from 'lucide-react';
import { useMemo, useState } from 'react';
import type { Cell, Row } from '@/lib/api';
import { formatCell, humanize, isMeasure } from '@/lib/format';
import { cn } from '@/lib/utils';
import { ScrollTable } from './scroll-table';
import { Button } from './ui/button';
import { TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui/table';

const PAGE = 10;

const compare = (a: Cell, b: Cell) =>
  typeof a === 'number' && typeof b === 'number' ? a - b : String(a).localeCompare(String(b), 'en', { numeric: true });

export function ResultTable({ rows, hiddenRows = 0, truncated }: { rows: Row[]; hiddenRows?: number; truncated?: boolean }) {
  const [sort, setSort] = useState<{ column: string; dir: 1 | -1 } | null>(null);
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(0);
  const columns = useMemo(() => Object.keys(rows[0]).map((name) => ({ name, numeric: isMeasure(rows, name) })), [rows]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const found = q
      ? rows.filter((r) => columns.some((c) => formatCell(r[c.name], c.name).toLowerCase().includes(q) || String(r[c.name]).toLowerCase().includes(q)))
      : rows;
    if (!sort) return found;
    // Empty values stay last in both directions.
    return [...found].sort((a, b) => {
      const [x, y] = [a[sort.column], b[sort.column]];
      if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1;
      return compare(x, y) * sort.dir;
    });
  }, [rows, columns, query, sort]);

  const pages = Math.max(1, Math.ceil(shown.length / PAGE));
  const current = Math.min(page, pages - 1);
  const toggle = (column: string) => {
    setPage(0);
    setSort((s) => (s?.column !== column ? { column, dir: 1 } : s.dir === 1 ? { column, dir: -1 } : null));
  };

  return (
    <div>
      {rows.length > PAGE && (
        <label className="flex items-center gap-2 border-b border-border px-4 focus-within:bg-muted/50">
          <Search className="size-4 text-muted-foreground" aria-hidden />
          <input value={query} placeholder="Search in these rows" aria-label="Search in these rows"
            onChange={(e) => { setQuery(e.target.value); setPage(0); }}
            className="h-10 w-full bg-transparent text-sm outline-none placeholder:text-muted-foreground pointer-coarse:h-11 pointer-coarse:text-base" />
        </label>
      )}
      <ScrollTable label="Result rows" className="tabular-nums">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              {columns.map((c) => {
                const dir = sort?.column === c.name ? sort.dir : 0;
                const Icon = dir === 1 ? ArrowUp : dir === -1 ? ArrowDown : ChevronsUpDown;
                return (
                  <TableHead key={c.name} scope="col" aria-sort={dir === 1 ? 'ascending' : dir === -1 ? 'descending' : 'none'} className="p-0">
                    <button type="button" onClick={() => toggle(c.name)}
                      className={cn('flex w-full items-center gap-1 px-4 py-2.5 whitespace-nowrap text-muted-foreground -outline-offset-2 hover:text-foreground', c.numeric && 'flex-row-reverse')}>
                      {humanize(c.name)}
                      <Icon className={cn('size-3.5', !dir && 'opacity-50')} aria-hidden />
                    </button>
                  </TableHead>
                );
              })}
            </TableRow>
          </TableHeader>
          <TableBody>
            {shown.slice(current * PAGE, (current + 1) * PAGE).map((row, i) => (
              <TableRow key={i}>
                {columns.map((c) => (
                  <TableCell key={c.name} className={cn('max-w-80 truncate px-4 py-2', c.numeric && 'text-right')}
                    title={typeof row[c.name] === 'string' && (row[c.name] as string).length > 40 ? String(row[c.name]) : undefined}>
                    {formatCell(row[c.name], c.name)}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
      </ScrollTable>
      {!shown.length && <p className="px-4 py-6 text-center text-sm text-muted-foreground">No row contains “{query}”.</p>}
      {(pages > 1 || hiddenRows > 0) && (
        <div className="flex items-center justify-between gap-3 border-t border-border py-1.5 pr-2 pl-4 text-sm text-muted-foreground">
          <span>
            {shown.length ? `${current * PAGE + 1}–${Math.min(shown.length, (current + 1) * PAGE)} of ${shown.length} rows` : '0 rows'}
            {hiddenRows > 0 && ` (${hiddenRows.toLocaleString('en-US')} more not saved; ask again to load them)`}
            {truncated && !hiddenRows && ' (the full result has more)'}
          </span>
          {pages > 1 && (
            <span className="flex">
              <Button variant="ghost" size="icon" aria-label="Previous page" disabled={current === 0} onClick={() => setPage(current - 1)}><ChevronLeft /></Button>
              <Button variant="ghost" size="icon" aria-label="Next page" disabled={current === pages - 1} onClick={() => setPage(current + 1)}><ChevronRight /></Button>
            </span>
          )}
        </div>
      )}
    </div>
  );
}
