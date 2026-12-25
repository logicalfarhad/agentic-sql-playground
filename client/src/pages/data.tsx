import { MessageCircleQuestion, Search } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router';
import { Button } from '@/components/ui/controls';
import { api, type SchemaTable } from '@/lib/api';
import { humanize } from '@/lib/format';
import { useStore } from '@/lib/store';

export function DataPage() {
  const [tables, setTables] = useState<SchemaTable[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const navigate = useNavigate();
  const load = () => {
    setError(null);
    api.schema().then(setTables, (e: Error) => setError(e.message));
  };
  useEffect(load, []);

  const q = query.trim().toLowerCase();
  const shown = (tables ?? []).filter((t) => !q || t.table.includes(q) || t.columns.some((c) => c.name.includes(q)));

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto grid max-w-5xl gap-6 px-4 py-8 sm:px-6">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Data</h1>
          <p className="mt-1 max-w-2xl text-muted">Pagila, an open-source sample database of a DVD rental business. The agents can read these tables but never change them.</p>
        </div>
        {error && (
          <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl border border-danger/40 bg-danger-soft p-4">
            <p className="flex-1">{error}</p><Button onClick={load}>Try again</Button>
          </div>
        )}
        {tables && (
          <>
            <label className="flex max-w-md items-center gap-2 rounded-lg border border-line-strong/60 bg-panel px-3 focus-within:border-accent">
              <Search className="size-4 text-muted" aria-hidden />
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Find a table or column" aria-label="Find a table or column"
                className="h-10 w-full bg-transparent outline-none placeholder:text-muted" />
            </label>
            <div className="gap-4 md:columns-2">
              {shown.map((t) => (
                <section key={t.table} className="mb-4 break-inside-avoid overflow-hidden rounded-xl border border-line bg-panel">
                  <div className="flex items-center justify-between gap-2 border-b border-line py-2 pr-2 pl-4">
                    <h2 className="font-mono text-sm font-medium">{t.table}</h2>
                    <Button variant="ghost" onClick={() => { useStore.getState().set({ draft: `What is in the ${t.table} table?` }); navigate('/'); }}>
                      <MessageCircleQuestion />Ask<span className="sr-only"> about {humanize(t.table)}</span>
                    </Button>
                  </div>
                  {t.description && <p className="px-4 pt-3 text-sm text-muted">{t.description}</p>}
                  <dl className="grid gap-1 px-4 py-3 text-[13px]">
                    {t.columns.map((c) => (
                      <div key={c.name} className="flex flex-wrap justify-between gap-x-4">
                        <dt className="font-mono">{c.name}</dt>
                        <dd className="text-muted">{c.type}</dd>
                        {c.description && <dd className="w-full text-muted">{c.description}</dd>}
                      </div>
                    ))}
                  </dl>
                </section>
              ))}
            </div>
            {!shown.length && <p className="text-muted">No table or column contains “{query}”.</p>}
          </>
        )}
      </div>
    </div>
  );
}
