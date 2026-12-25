import { ArrowUp } from 'lucide-react';
import { useEffect, useRef } from 'react';
import { DESIGNS, MODES } from '@/lib/designs';
import type { Mode } from '@/lib/api';
import { useStore } from '@/lib/store';
import { Button, Select, Switch, Tip } from './ui/controls';

export function Composer({ busy, onAsk, lastQuestion, notice }:
  { busy: boolean; onAsk: (question: string) => void; lastQuestion?: string; notice?: string }) {
  const { draft, model, models, mode, reviewSql, set } = useStore();
  const box = useRef<HTMLTextAreaElement>(null);

  // Ready to type at once with a real keyboard; on a phone it would open the on-screen one.
  useEffect(() => {
    if (matchMedia('(pointer: fine)').matches) box.current?.focus();
  }, []);

  const submit = () => {
    const question = draft.trim();
    if (question && !busy) onAsk(question);
  };

  return (
    <form onSubmit={(e) => { e.preventDefault(); submit(); }}
      className="rounded-2xl border border-line-strong/60 bg-panel shadow-sm shadow-black/5 transition-colors focus-within:border-accent">
      {notice && <p className="border-b border-line px-4 py-2 text-sm text-muted">{notice}</p>}
      <textarea ref={box} value={draft} rows={1} aria-label="Your question"
        placeholder="Ask about films, customers or revenue"
        onChange={(e) => set({ draft: e.target.value })}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return; // Enter confirms a character here
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            submit();
          } else if (e.key === 'ArrowUp' && !draft && lastQuestion) {
            e.preventDefault();
            set({ draft: lastQuestion });
          }
        }}
        className="field-sizing-content block max-h-48 min-h-12 w-full resize-none bg-transparent px-4 pt-3.5 pb-1 placeholder:truncate outline-none placeholder:text-muted" />
      <div className="flex items-center gap-1 px-2 pb-2 sm:pt-1">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-1">
          <Select label="Agent design" value={mode} onChange={(v) => set({ mode: v as Mode })}
            options={MODES.map((m) => ({ value: m, label: DESIGNS[m].name, hint: DESIGNS[m].short }))} />
          {models.length > 0 && <Select label="Language model" value={model} onChange={(v) => set({ model: v })} options={models.map((m) => ({ value: m, label: m }))} />}
          <Tip label="Shows you every query before it runs. Expensive queries always ask.">
            <span><Switch checked={reviewSql} onChange={(v) => set({ reviewSql: v })}>Review SQL</Switch></span>
          </Tip>
        </div>
        <Button type="submit" variant="primary" size="icon" aria-label="Send question" disabled={busy || !draft.trim()} className="self-end rounded-full"><ArrowUp /></Button>
      </div>
    </form>
  );
}
