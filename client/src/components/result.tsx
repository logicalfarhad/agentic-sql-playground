import { Tabs } from 'radix-ui';
import { lazy, Suspense } from 'react';
import type { ChatResponse } from '@/lib/api';
import { formatCell, humanize, isNumeric, isMeasure, isTemporal } from '@/lib/format';
import type { ChartSpec, Row } from '@/lib/api';
import { ResultTable } from './result-table';
import { SqlBlock } from './sql-block';

const ResultChart = lazy(() => import('./result-chart')); // the chart library is the largest part

// Mirrors chartDefaults() without loading the chart library.
const canChart = (rows: Row[], spec: ChartSpec | null) => {
  const columns = Object.keys(rows[0] ?? {});
  if (rows.length < 2 || columns.length < 2) return false;
  if (spec && columns.includes(spec.x) && columns.includes(spec.y) && isNumeric(rows, spec.y)) return true;
  return columns.some((c) => isMeasure(rows, c));
};

export function Result({ response, hiddenRows }: { response: ChatResponse; hiddenRows?: number }) {
  const rows = response.queryResult || [];
  if (!rows.length && !response.sql) return null;
  const columns = Object.keys(rows[0] ?? {});
  const single = rows.length === 1 && columns.length === 1;
  const chart = canChart(rows, response.chart);
  // Open on the chart if the chart agent made one, or if the rows are a trend over time.
  const chartFirst = chart && (response.chart !== null || columns.some((c) => isTemporal(rows, c)));
  const tabs = [
    chart && { id: 'chart', label: 'Chart' },
    rows.length > 0 && { id: 'table', label: single ? 'Result' : 'Table' },
    response.sql && { id: 'sql', label: 'SQL' },
  ].filter((t) => !!t);

  return (
    <Tabs.Root defaultValue={chartFirst ? 'chart' : rows.length ? 'table' : 'sql'}
      className="overflow-hidden rounded-xl border border-line bg-panel">
      <div className="flex items-center justify-between border-b border-line pr-4 pl-1.5">
        <Tabs.List aria-label="Result" className="flex">
          {tabs.map((t) => (
            <Tabs.Trigger key={t.id} value={t.id}
              className="-mb-px border-b-2 border-transparent px-3 py-2.5 text-sm font-medium text-muted -outline-offset-4 transition-colors hover:text-ink data-[state=active]:border-accent data-[state=active]:text-ink">
              {t.label}
            </Tabs.Trigger>
          ))}
        </Tabs.List>
        {rows.length > 1 && <span className="text-xs text-muted">{(response.plan?.filter((p) => p.sql).length ?? 0) > 1 && 'Last part of the question, '}{(rows.length + (hiddenRows ?? 0)).toLocaleString('en-US')} rows</span>}
      </div>
      <Tabs.Content value="chart" className="outline-none">
        <Suspense fallback={<div className="h-80" />}><ResultChart rows={rows} spec={response.chart} /></Suspense>
      </Tabs.Content>
      <Tabs.Content value="table" className="outline-none">
        {single ? (
          <div className="p-4">
            <div className="text-sm text-muted">{humanize(columns[0])}</div>
            <div className="text-3xl font-semibold tracking-tight">{formatCell(rows[0][columns[0]], columns[0])}</div>
          </div>
        ) : rows.length > 0 && <ResultTable rows={rows} hiddenRows={hiddenRows} />}
      </Tabs.Content>
      {response.sql && <Tabs.Content value="sql" className="outline-none"><SqlBlock sql={response.sql} /></Tabs.Content>}
    </Tabs.Root>
  );
}
