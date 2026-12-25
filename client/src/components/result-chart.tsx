import { ChartColumn, ChartLine, ChartPie } from 'lucide-react';
import { ToggleGroup } from 'radix-ui';
import { useState } from 'react';
import { Bar, BarChart, CartesianGrid, Cell as Slice, LabelList, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { ChartSpec, Row } from '@/lib/api';
import { formatCell, formatTick, humanize, isMeasure, isNumeric, isTemporal } from '@/lib/format';
import { Select, Tip } from './ui/controls';

const MAX_BARS = 25;
const MAX_SLICES = 6;
const TICK = { fill: 'var(--muted)', fontSize: 12 };

type Kind = ChartSpec['chart_type'];

/** Which columns can be drawn, and a sensible first choice. null = nothing to chart. */
export function chartDefaults(rows: Row[], spec: ChartSpec | null) {
  const columns = Object.keys(rows[0] ?? {});
  const numeric = columns.filter((c) => isNumeric(rows, c));
  if (rows.length < 2 || columns.length < 2 || !numeric.length) return null;
  if (spec && columns.includes(spec.x) && numeric.includes(spec.y)) return { x: spec.x, y: spec.y, kind: spec.chart_type };
  const y = numeric.find((c) => isMeasure(rows, c));
  if (!y) return null; // only ids and years: a chart of them says nothing
  const x = columns.find((c) => c !== y && !numeric.includes(c)) ?? columns.find((c) => c !== y)!;
  return { x, y, kind: (isTemporal(rows, x) ? 'line' : 'bar') as Kind };
}

function Readout({ active, payload, x, y }: { active?: boolean; payload?: { payload: { raw: Row } }[]; x: string; y: string }) {
  const row = active && payload?.[0]?.payload.raw;
  if (!row) return null;
  return (
    <div className="rounded-lg border border-line bg-panel px-3 py-2 text-sm shadow-lg shadow-black/10">
      <div className="font-semibold tabular-nums">{formatCell(row[y], y)}</div>
      <div className="text-muted">{formatCell(row[x], x)}</div>
    </div>
  );
}

// Keeps abbreviations: "Store ID" -> "store ID".
const lower = (s: string) => s.charAt(0).toLowerCase() + s.slice(1);
const shorten = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

export default function ResultChart({ rows, spec }: { rows: Row[]; spec: ChartSpec | null }) {
  const start = chartDefaults(rows, spec)!;
  const [x, setX] = useState(start.x);
  const [y, setY] = useState(start.y);
  const [kind, setKind] = useState<Kind>(start.kind);

  const columns = Object.keys(rows[0]);
  const numeric = columns.filter((c) => isNumeric(rows, c));
  // A share of a whole needs a few positive parts; anything else is a wrong picture.
  const pieOk = rows.length <= MAX_SLICES && rows.every((r) => typeof r[y] === 'number' && (r[y] as number) >= 0) && rows.some((r) => r[y] !== 0);
  const drawn = kind === 'pie' && !pieOk ? 'bar' : kind;

  const visible = drawn === 'bar' ? rows.slice(0, MAX_BARS) : rows;
  const data = visible.map((raw, i) => ({ i, label: formatCell(raw[x], x), value: raw[y] as number | null, raw }));
  const longest = Math.max(...data.map((d) => d.label.length));
  const sideways = drawn === 'bar' && !isTemporal(rows, x) && (data.length > 6 || longest > 10);
  const total = drawn === 'pie' ? data.reduce((sum, d) => sum + (d.value ?? 0), 0) : 0;
  const labelAt = (i: number) => data[i]?.label ?? '';
  const axis = { tick: TICK, tickLine: false, axisLine: { stroke: 'var(--line)' } };
  const suggested = spec && spec.x === x && spec.y === y && spec.chart_type === drawn;
  // The backend's fallback title is built from raw column names.
  const title = (suggested && !spec.title?.includes('_') && spec.title) || `${humanize(y)} by ${lower(humanize(x))}`;
  const tooltip = <Tooltip content={<Readout x={x} y={y} />} cursor={drawn === 'line' ? { stroke: 'var(--line-strong)' } : { fill: 'var(--hover)', opacity: 0.6 }} isAnimationActive={false} />;
  const numberLabel = (v: unknown) => (typeof v === 'number' ? formatTick(v) : '');

  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-1 gap-y-1 border-b border-line px-2 py-1.5">
        <Select label="Value" prefix="Show" value={y} onChange={setY} options={numeric.map((c) => ({ value: c, label: humanize(c) }))} />
        <Select label="Grouped by" prefix="by" value={x} onChange={setX} options={columns.filter((c) => c !== y).map((c) => ({ value: c, label: humanize(c) }))} />
        <ToggleGroup.Root type="single" value={drawn} aria-label="Chart type" className="ml-auto flex gap-0.5"
          onValueChange={(v) => v && setKind(v as Kind)}>
          {([['bar', 'Bar chart', ChartColumn], ['line', 'Line chart', ChartLine], ['pie', pieOk ? 'Pie chart' : `Pie chart (up to ${MAX_SLICES} positive values)`, ChartPie]] as const).map(([v, label, Icon]) => (
            <Tip key={v} label={label}>
              <span>
                <ToggleGroup.Item value={v} aria-label={label} disabled={v === 'pie' && !pieOk}
                  className="flex size-8 items-center justify-center rounded-lg text-muted transition-colors hover:bg-hover hover:text-ink disabled:opacity-40 data-[state=on]:bg-accent-soft data-[state=on]:text-accent pointer-coarse:size-11">
                  <Icon className="size-4" />
                </ToggleGroup.Item>
              </span>
            </Tip>
          ))}
        </ToggleGroup.Root>
      </div>

      <figure className="px-4 pt-4 pb-3">
        <figcaption className="mb-3 text-sm font-medium">{title}</figcaption>
        <div style={{ height: sideways ? data.length * 30 + 34 : 280 }}>
          <ResponsiveContainer width="100%" height="100%">
            {drawn === 'pie' ? (
              <PieChart accessibilityLayer>
                {tooltip}
                <Pie data={data} dataKey="value" nameKey="label" innerRadius="55%" outerRadius="90%" stroke="var(--panel)" strokeWidth={2} isAnimationActive={false}>
                  {data.map((d) => <Slice key={d.i} fill={`var(--chart-${d.i + 1})`} />)}
                </Pie>
              </PieChart>
            ) : drawn === 'line' ? (
              <LineChart data={data} margin={{ top: 8, right: 16, left: 0, bottom: 0 }} accessibilityLayer>
                <CartesianGrid stroke="var(--line)" vertical={false} />
                <XAxis dataKey="i" {...axis} tickFormatter={labelAt} minTickGap={24} tickMargin={8} />
                <YAxis {...axis} axisLine={false} width="auto" tickCount={6} tickFormatter={formatTick} />
                {tooltip}
                <Line dataKey="value" stroke="var(--chart-1)" strokeWidth={2} strokeLinecap="round" isAnimationActive={false}
                  dot={data.length <= 31 ? { r: 4, fill: 'var(--chart-1)', stroke: 'var(--panel)', strokeWidth: 2 } : false}
                  activeDot={{ r: 6, fill: 'var(--chart-1)', stroke: 'var(--panel)', strokeWidth: 2 }} />
              </LineChart>
            ) : sideways ? (
              <BarChart layout="vertical" data={data} margin={{ top: 0, right: 56, left: 0, bottom: 0 }} accessibilityLayer>
                <XAxis type="number" hide domain={[(min: number) => Math.min(0, min), 'dataMax']} />
                <YAxis type="category" dataKey="i" {...axis} width={Math.min(170, longest * 7.5 + 12)} interval={0} tickFormatter={(i) => shorten(labelAt(i), 21)} />
                {tooltip}
                <Bar dataKey="value" fill="var(--chart-1)" maxBarSize={18} radius={[0, 4, 4, 0]} isAnimationActive={false}>
                  <LabelList dataKey="value" position="right" formatter={numberLabel} fill="var(--ink)" fontSize={12} />
                </Bar>
              </BarChart>
            ) : (
              <BarChart data={data} margin={{ top: 20, right: 8, left: 0, bottom: 0 }} accessibilityLayer>
                <CartesianGrid stroke="var(--line)" vertical={false} />
                <XAxis dataKey="i" {...axis} tickFormatter={(i) => shorten(labelAt(i), 14)} tickMargin={8} />
                <YAxis {...axis} axisLine={false} width="auto" tickCount={6} tickFormatter={formatTick} />
                {tooltip}
                <Bar dataKey="value" fill="var(--chart-1)" maxBarSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false}>
                  {data.length <= 8 && <LabelList dataKey="value" position="top" formatter={numberLabel} fill="var(--ink)" fontSize={12} />}
                </Bar>
              </BarChart>
            )}
          </ResponsiveContainer>
        </div>
        {drawn === 'pie' && (
          <ul className="mx-auto mt-3 grid max-w-sm gap-1.5 text-sm">
            {data.map((d) => (
              <li key={d.i} className="flex items-center gap-2">
                <span className="size-2.5 rounded-xs" style={{ background: `var(--chart-${d.i + 1})` }} aria-hidden />
                <span className="truncate">{d.label}</span>
                <span className="ml-auto text-muted tabular-nums">{formatCell(d.value, y)} ({Math.round(((d.value ?? 0) / total) * 100)}%)</span>
              </li>
            ))}
          </ul>
        )}
        {visible.length < rows.length && (
          <p className="mt-2 text-xs text-muted">Showing the first {MAX_BARS} of {rows.length} rows. The table has all of them.</p>
        )}
      </figure>
    </div>
  );
}
