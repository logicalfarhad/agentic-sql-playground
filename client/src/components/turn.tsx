import { RotateCcw, ThumbsUp, TriangleAlert } from 'lucide-react';
import { useEffect, useState } from 'react';
import { DESIGNS } from '@/lib/designs';
import { formatSeconds } from '@/lib/format';
import { useStore, type Turn as TurnData } from '@/lib/store';
import { CopyButton } from './copy-button';
import { InterruptCard } from './interrupt-card';
import { Markdown } from './markdown';
import { Result } from './result';
import { Steps } from './steps';
import { Button } from './ui/button';
import { Tip } from './tip';

/** The API answers in one piece, so show the time that passed instead of invented steps. */
function Working({ since }: { since: number }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.floor((now - since) / 1000));
  return (
    <div className="flex items-center gap-3 text-muted-foreground">
      <span className="flex gap-1" aria-hidden>
        {[0, 1, 2].map((i) => <span key={i} className="size-1.5 animate-pulse rounded-full bg-primary" style={{ animationDelay: `${i * 0.2}s` }} />)}
      </span>
      <span role="status">Working on it</span>
      <span className="text-sm tabular-nums" aria-hidden>{seconds} s</span>
      {seconds >= 20 && <span className="hidden text-sm sm:inline">The first question after a break takes longer: the model has to load.</span>}
    </div>
  );
}

export function Turn({ chatId, turn, isLast }: { chatId: string; turn: TurnData; isLast: boolean }) {
  const { answer, retry, rate } = useStore.getState();
  const r = turn.response;

  return (
    <article className="grid animate-rise scroll-mt-6 gap-4" data-turn={turn.id}>
      <h2 className="text-xl font-semibold tracking-tight text-balance [overflow-wrap:anywhere]">{turn.question}</h2>

      {turn.status === 'pending' && <Working since={turn.startedAt} />}

      {turn.status === 'interrupted' && r?.interrupt && (
        isLast
          ? <InterruptCard key={r.interrupt.id} interrupt={r.interrupt} busy={false} onAnswer={(v) => answer(chatId, turn.id, v)} />
          : <p className="text-muted-foreground">Skipped: you asked something else before answering.</p>
      )}

      {turn.status === 'error' && (
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl border border-destructive/40 bg-destructive-soft p-4">
          <TriangleAlert className="size-5 shrink-0 text-destructive" aria-hidden />
          <p className="min-w-48 flex-1 [overflow-wrap:anywhere]">{turn.error}</p>
          {isLast && <Button variant="outline" onClick={() => retry(chatId, turn.id)}><RotateCcw />Try again</Button>}
        </div>
      )}

      {turn.status === 'done' && r && (
        <>
          <Markdown text={r.query} foldTables={r.queryResult !== false} />
          <Result response={r} hiddenRows={turn.hiddenRows} />
          <div className="grid gap-1">
            <Steps response={r} />
            <div className="flex flex-wrap items-center gap-x-1 gap-y-1">
              <CopyButton text={r.query} label="Copy answer" />
              {r.sql && (turn.feedback === 'saved' ? (
                <span role="status" className="inline-flex h-8 items-center gap-2 px-2 text-sm text-success"><ThumbsUp className="size-4" aria-hidden />Saved as an example</span>
              ) : (
                <Tip label="Saves the question and its query, so the agents can reuse it">
                  <Button variant="ghost" disabled={turn.feedback === 'saving'} onClick={() => rate(chatId, turn.id)} className="px-2 text-muted-foreground">
                    <ThumbsUp />{turn.feedback === 'error' ? 'Not saved, try again' : 'Mark as correct'}
                  </Button>
                </Tip>
              ))}
              <span className="ml-auto text-xs text-muted-foreground">
                {[DESIGNS[turn.mode].name, r.model, turn.seconds !== undefined && formatSeconds(turn.seconds)].filter(Boolean).join(', ')}
              </span>
            </div>
          </div>
        </>
      )}
    </article>
  );
}
