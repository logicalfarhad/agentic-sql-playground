import { lazy, Suspense } from 'react';
import type { ChatResponse } from '@/lib/api';
import { formatCell, humanize, isNumeric, isMeasure, isTemporal } from '@/lib/format';
import type { ChartSpec, Row } from '@/lib/api';
import { ResultTable } from './result-table';
import { SqlBlock } from './sql-block';
import { Tabs, TabsContent, TabsList, TabsTrigger } from './ui/tabs';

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
    <Tabs defaultValue={chartFirst ? 'chart' : rows.length ? 'table' : 'sql'}
      className="gap-0 overflow-hidden rounded-xl border bg-card">
      <div className="flex items-center justify-between border-b border-border pr-4 pl-1.5">
        <TabsList variant="line" aria-label="Result" className="h-10! p-0 pointer-coarse:h-11!">
          {tabs.map((t) => (
            <TabsTrigger key={t.id} value={t.id} className="h-full px-2.5 text-muted-foreground after:bottom-0! after:bg-primary">
              {t.label}
            </TabsTrigger>
          ))}
        </TabsList>
        {rows.length > 1 && <span className="text-xs text-muted-foreground">{(response.plan?.filter((p) => p.sql).length ?? 0) > 1 && 'Last part of the question, '}{(rows.length + (hiddenRows ?? 0)).toLocaleString('en-US')} rows</span>}
      </div>
      <TabsContent value="chart">
        <Suspense fallback={<div className="h-80" />}><ResultChart rows={rows} spec={response.chart} /></Suspense>
      </TabsContent>
      <TabsContent value="table">
        {single ? (
          <div className="p-4">
            <div className="text-sm text-muted-foreground">{humanize(columns[0])}</div>
            <div className="text-3xl font-semibold tracking-tight">{formatCell(rows[0][columns[0]], columns[0])}</div>
          </div>
        ) : rows.length > 0 && <ResultTable rows={rows} hiddenRows={hiddenRows} />}
      </TabsContent>
      {response.sql && <TabsContent value="sql"><SqlBlock sql={response.sql} /></TabsContent>}
    </Tabs>
  );
}
