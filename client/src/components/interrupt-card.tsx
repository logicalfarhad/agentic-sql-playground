import { useState } from 'react';
import type { Interrupt } from '@/lib/api';
import { formatSql } from '@/lib/sql';
import { Button } from './ui/controls';

const FIELD = 'w-full rounded-lg border border-line-strong/60 bg-panel px-3 py-2 disabled:opacity-60';

/** The agent paused and waits for the user. `onAnswer` resumes it. */
export function InterruptCard({ interrupt, busy, onAnswer }: { interrupt: Interrupt; busy: boolean; onAnswer: (value: unknown) => void }) {
  const original = interrupt.type === 'sql_approval' ? formatSql(interrupt.sql) : '';
  const [sql, setSql] = useState(original);
  const edited = sql.trim() !== original;
  const [text, setText] = useState('');

  return (
    <section aria-label="The agent needs your answer" className="grid gap-3 rounded-xl border border-warn/40 bg-warn-soft p-4">
      {interrupt.type === 'clarify' && (
        <>
          <h3 className="font-semibold">{interrupt.question}</h3>
          <div className="flex flex-wrap gap-2">
            {(interrupt.options ?? []).map((o) => (
              <Button key={o} disabled={busy} onClick={() => onAnswer(o)} className="h-auto min-h-8 py-1.5 text-left whitespace-normal">{o}</Button>
            ))}
          </div>
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) onAnswer(text.trim()); }}>
            <input value={text} onChange={(e) => setText(e.target.value)} disabled={busy} aria-label="Your own answer" placeholder="Or type your own answer" className={FIELD} />
            <Button type="submit" variant="primary" size="md" disabled={busy || !text.trim()}>Answer</Button>
          </form>
        </>
      )}
      {interrupt.type === 'sql_approval' && (
        <>
          <div>
            <h3 className="font-semibold">Run this query?</h3>
            <p className="text-sm text-muted">{interrupt.reason} You can edit it first.</p>
          </div>
          <textarea value={sql} onChange={(e) => setSql(e.target.value)} disabled={busy} aria-label="SQL query" spellCheck={false}
            className={`${FIELD} field-sizing-content max-h-80 min-h-24 font-mono text-[13px] leading-relaxed pointer-coarse:text-base`} />
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" disabled={busy || !sql.trim()}
              onClick={() => onAnswer(edited ? { action: 'edit', sql } : { action: 'approve' })}>
              {edited ? 'Run edited query' : 'Run query'}
            </Button>
            <Button disabled={busy} onClick={() => onAnswer({ action: 'reject' })}>Don’t run</Button>
          </div>
        </>
      )}
      {interrupt.type === 'profile_approval' && (
        <>
          <div>
            <h3 className="font-semibold">Profile the whole table?</h3>
            <p className="text-sm text-muted">{interrupt.reason}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" disabled={busy} onClick={() => onAnswer({ action: 'approve' })}>Profile {interrupt.table}</Button>
            <Button disabled={busy} onClick={() => onAnswer({ action: 'reject' })}>Don’t profile</Button>
          </div>
        </>
      )}
    </section>
  );
}
