import { MessageCircleQuestion, Search, Table2 } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router';
import { ErrorAlert } from '@/components/error-alert';
import { PageHeader } from '@/components/page-header';
import { ScrollTable } from '@/components/scroll-table';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { api, type SchemaTable } from '@/lib/api';
import { humanize } from '@/lib/format';
import { useStore } from '@/lib/store';
import { cn } from '@/lib/utils';

export function DataPage() {
  const [tables, setTables] = useState<SchemaTable[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [params, setParams] = useSearchParams();
  const picked = params.get('table') ?? 'film';
  const navigate = useNavigate();
  const load = () => {
    setError(null);
    api.schema().then(setTables, (e: Error) => setError(e.message));
  };
  useEffect(load, []);

  const q = query.trim().toLowerCase();
  const shown = (tables ?? []).filter((t) => !q || t.table.includes(q) || t.columns.some((c) => c.name.includes(q)));
  const table = shown.find((t) => t.table === picked) ?? shown[0];
  const described = table?.columns.some((c) => c.description);

  return (
    <div className="relative h-full overflow-y-auto">
      <div className="mx-auto grid max-w-5xl gap-6 px-4 py-8 sm:px-6">
        <PageHeader title="Data">Pagila, an open-source sample database of a DVD rental business. The agents can read these tables but never change them.</PageHeader>
        {error && <ErrorAlert message={error} onRetry={load} />}
        {!tables && !error && <div role="status" aria-label="Loading the tables"><Skeleton className="h-96 rounded-xl" /></div>}
        {tables && (
          <Card className="grid gap-0 py-0 md:grid-cols-[16rem_1fr]">
            <div className="border-b border-border md:border-r md:border-b-0">
              <div className="relative border-b border-border p-2">
                <Search className="absolute top-4.5 left-4.5 size-4 text-muted-foreground" aria-hidden />
                <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Find a table or column" aria-label="Find a table or column" className="h-9 pl-9" />
              </div>
              <ul aria-label="Tables" className="max-h-56 overflow-y-auto p-2 md:max-h-none">
                {shown.map((t) => (
                  <li key={t.table}>
                    <button type="button" aria-pressed={t === table} onClick={() => setParams({ table: t.table }, { replace: true })}
                      className={cn('flex min-h-8 w-full items-center gap-2 rounded-md px-2.5 text-left text-sm transition-colors hover:bg-muted pointer-coarse:min-h-11', t === table && 'bg-primary-soft font-medium text-primary hover:bg-primary-soft')}>
                      <Table2 className="size-4 shrink-0 opacity-70" aria-hidden />
                      <span className="truncate">{t.table}</span>
                      <span className={cn('ml-auto text-xs tabular-nums', t !== table && 'text-muted-foreground')}>{t.columns.length}<span className="sr-only"> columns</span></span>
                    </button>
                  </li>
                ))}
              </ul>
              {!shown.length && <p className="px-4 pb-4 text-sm text-muted-foreground">No table or column contains “{query}”.</p>}
            </div>
            {table && (
              <section aria-label={`Table ${table.table}`} className="min-w-0">
                <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
                  <div>
                    <h2 className="font-mono text-base font-semibold">{table.table}</h2>
                    <p className="mt-0.5 text-sm text-muted-foreground">{table.description || `${table.columns.length} columns`}</p>
                  </div>
                  <Button variant="outline" onClick={() => { useStore.getState().set({ draft: `What is in the ${table.table} table?` }); navigate('/'); }}>
                    <MessageCircleQuestion />Ask<span className="sr-only"> about {humanize(table.table)}</span>
                  </Button>
                </div>
                <div className="border-t border-border">
                  <ScrollTable label="Columns">
                    <TableHeader className="bg-muted/50">
                      <TableRow>{['Column', 'Type', described && 'Description'].map((h) => h && <TableHead key={h} scope="col" className="h-9 px-5 text-muted-foreground">{h}</TableHead>)}</TableRow>
                    </TableHeader>
                    <TableBody>
                      {table.columns.map((c) => (
                        <TableRow key={c.name}>
                          <TableCell className={cn('px-5 font-mono text-[13px]', q && c.name.includes(q) && 'font-semibold text-primary')}>{c.name}</TableCell>
                          <TableCell className="px-5 text-muted-foreground">{c.type}</TableCell>
                          {described && <TableCell className="px-5 whitespace-normal text-muted-foreground">{c.description}</TableCell>}
                        </TableRow>
                      ))}
                    </TableBody>
                  </ScrollTable>
                </div>
              </section>
            )}
          </Card>
        )}
      </div>
    </div>
  );
}
