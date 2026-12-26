import { useState } from 'react';
import type { Interrupt } from '@/lib/api';
import { formatSql } from '@/lib/sql';
import { Button } from './ui/button';
import { Card } from './ui/card';
import { Input } from './ui/input';
import { Textarea } from './ui/textarea';

/** The agent paused and waits for the user. `onAnswer` resumes it. */
export function InterruptCard({ interrupt, busy, onAnswer }: { interrupt: Interrupt; busy: boolean; onAnswer: (value: unknown) => void }) {
  const original = interrupt.type === 'sql_approval' ? formatSql(interrupt.sql) : '';
  const [sql, setSql] = useState(original);
  const edited = sql.trim() !== original;
  const [text, setText] = useState('');

  return (
    <Card role="region" aria-label="The agent needs your answer" className="gap-3 bg-warning-soft px-(--card-spacing) text-base ring-warning/40">
      {interrupt.type === 'clarify' && (
        <>
          <h3 className="font-semibold">{interrupt.question}</h3>
          <div className="flex flex-wrap gap-2">
            {(interrupt.options ?? []).map((o) => (
              <Button variant="outline" key={o} disabled={busy} onClick={() => onAnswer(o)} className="h-auto min-h-8 py-1.5 text-left whitespace-normal">{o}</Button>
            ))}
          </div>
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) onAnswer(text.trim()); }}>
            <Input value={text} onChange={(e) => setText(e.target.value)} disabled={busy} aria-label="Your own answer" placeholder="Or type your own answer" className="h-9 bg-card" />
            <Button type="submit" size="lg" disabled={busy || !text.trim()}>Answer</Button>
          </form>
        </>
      )}
      {interrupt.type === 'sql_approval' && (
        <>
          <div>
            <h3 className="font-semibold">Run this query?</h3>
            <p className="text-sm text-muted-foreground">{interrupt.reason} You can edit it first.</p>
          </div>
          <Textarea value={sql} onChange={(e) => setSql(e.target.value)} disabled={busy} aria-label="SQL query" spellCheck={false}
            className="max-h-80 min-h-24 bg-card font-mono leading-relaxed md:text-[13px]" />
          <div className="flex flex-wrap gap-2">
            <Button disabled={busy || !sql.trim()}
              onClick={() => onAnswer(edited ? { action: 'edit', sql } : { action: 'approve' })}>
              {edited ? 'Run edited query' : 'Run query'}
            </Button>
            <Button variant="outline" disabled={busy} onClick={() => onAnswer({ action: 'reject' })}>Don’t run</Button>
          </div>
        </>
      )}
      {interrupt.type === 'profile_approval' && (
        <>
          <div>
            <h3 className="font-semibold">Profile the whole table?</h3>
            <p className="text-sm text-muted-foreground">{interrupt.reason}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button disabled={busy} onClick={() => onAnswer({ action: 'approve' })}>Profile {interrupt.table}</Button>
            <Button variant="outline" disabled={busy} onClick={() => onAnswer({ action: 'reject' })}>Don’t profile</Button>
          </div>
        </>
      )}
    </Card>
  );
}
