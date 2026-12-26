import { ChevronRight } from 'lucide-react';
import type { ChatResponse, ToolStep } from '@/lib/api';
import { cn } from '@/lib/utils';
import { SqlBlock } from './sql-block';
import { Card } from './ui/card';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from './ui/collapsible';

const AGENTS: Record<string, string> = { sql_agent: 'SQL agent', analyst: 'Analyst', viz: 'Chart agent', viz_agent: 'Chart agent', profiler: 'Data profiler' };

const TOOLS: Record<string, string> = {
  list_tables: 'Looked up the tables',
  search_tables: 'Searched for matching tables',
  describe_table: 'Read a table’s columns',
  lookup_glossary: 'Looked up a business term',
  find_values: 'Searched for a value in the data',
  run_sql: 'Ran a query',
  explain_sql: 'Estimated a query’s cost',
  ask_user: 'Asked you a question',
  remember: 'Saved something to memory',
  profile_table: 'Profiled a table',
  handoff: 'Handed over to another agent',
  summarize_result: 'Summarized the result',
  'task:sql_analyst': 'Gave the SQL agent a task',
  'task:analyst': 'Gave the analyst a task',
  write_todos: 'Updated the to-do list',
  read_file: 'Read a saved result',
  write_file: 'Saved a note',
  ls: 'Listed the saved files',
  sql_cache: 'Reused an earlier, verified query',
  'reflect:checks': 'Checked the numbers and sent the draft back',
  'reflect:critic': 'Reviewed the draft and sent it back',
  'a2a:viz-agent': 'Asked the chart agent',
};

// Shown without their arguments: the SQL has its own tab, the others are internals.
const NO_DETAIL = new Set(['run_sql', 'explain_sql', 'write_todos', 'sql_cache', 'a2a:viz-agent']);

const detail = ({ tool, args }: ToolStep) => {
  if (NO_DETAIL.has(tool)) return '';
  // The full text is an instruction to the model; its first sentence says what was wrong.
  if (tool.startsWith('reflect:')) return String(args?.problem ?? '').split(/(?<=[^\d]\.|\d\.)\s/)[0].replace(/^Your answer/, 'The draft');
  if (tool.startsWith('task:')) return String(args?.description ?? '');
  return Object.values(args ?? {})
    .flat()
    .map((v) => (typeof v === 'object' ? JSON.stringify(v) : String(v)))
    .filter((v) => v && v !== '{}' && v !== 'null')
    .join(', ');
};

const Section = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <section><h3 className="mb-1.5 text-xs font-medium text-muted-foreground">{title}</h3>{children}</section>
);

/** How the answer came about: agents, plan, recalled examples, tool calls. */
export function Steps({ response: r }: { response: ChatResponse }) {
  const count = r.trace.length;
  const agents = r.route.map((a) => AGENTS[a] ?? a);
  if (!count && !agents.length && !r.plan?.length) return null;
  const summary = [count > 0 && `${count} step${count === 1 ? '' : 's'}`, agents.length > 1 && `${agents.length} agents`].filter(Boolean).join(', ');

  return (
    <Collapsible>
      <CollapsibleTrigger className="group -ml-1 flex items-center gap-1 rounded-md px-1 py-1 text-sm text-muted-foreground transition-colors hover:text-foreground">
        <ChevronRight className="size-4 transition-transform group-data-[state=open]:rotate-90" aria-hidden />
        How I got this{summary && ` (${summary})`}
      </CollapsibleTrigger>
      <CollapsibleContent className="animate-fade p-px pt-2">
        <Card className="gap-5 px-(--card-spacing)">
        {agents.length > 0 && <Section title="Agents">{agents.join(' → ')}</Section>}
        {!!r.plan?.length && (
          <Section title={r.mode === 'deep' ? 'To-do list' : 'Plan'}>
            <ol className="grid list-decimal gap-2 pl-5 marker:text-muted-foreground">
              {r.plan.map((p, i) => (
                <li key={i}>
                  {p.step ?? p.content}
                  {p.status !== 'completed' && <span className="text-muted-foreground"> ({p.status.replace('_', ' ')})</span>}
                  {p.sql && r.plan!.length > 1 && <SqlBlock sql={p.sql} className="mt-1.5 rounded-lg border border-border bg-card" />}
                </li>
              ))}
            </ol>
          </Section>
        )}
        {r.examples.length > 0 && (
          <Section title="Similar questions it remembered">
            <ul className="grid gap-1">{r.examples.map((q, i) => <li key={i}>{q}</li>)}</ul>
          </Section>
        )}
        {count > 0 && (
          <Section title="Steps">
            <ol>
              {r.trace.map((step, i) => (
                <li key={i} className="group/step relative flex min-w-0 gap-3 pb-3 last:pb-0">
                  <span className="absolute top-6 bottom-0 left-3 w-px bg-border group-last/step:hidden" aria-hidden />
                  <span className={cn('flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-medium tabular-nums', step.ok ? 'bg-muted text-muted-foreground' : 'bg-destructive-soft text-destructive')}>{i + 1}</span>
                  <span className="min-w-0 pt-0.5">
                    {TOOLS[step.tool] ?? step.tool}
                    {!step.ok && <span className="text-destructive"> (failed, tried again)</span>}
                    {detail(step) && <span className="line-clamp-2 text-muted-foreground [overflow-wrap:anywhere]">{detail(step)}</span>}
                  </span>
                </li>
              ))}
            </ol>
          </Section>
        )}
        </Card>
      </CollapsibleContent>
    </Collapsible>
  );
}
