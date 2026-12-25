import { Check } from 'lucide-react';
import { useNavigate } from 'react-router';
import { Button } from '@/components/ui/button';
import { DESIGNS, MODES } from '@/lib/designs';
import { useStore } from '@/lib/store';

export function AboutPage() {
  const { mode, set } = useStore();
  const navigate = useNavigate();
  return (
    <div className="relative h-full overflow-y-auto">
      <div className="mx-auto grid max-w-3xl gap-10 px-4 py-8 sm:px-6">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">How it works</h1>
          <p className="mt-2 leading-relaxed">
            You ask a question. Agents find the right tables, write a SQL query, run it and check the numbers before you see them. The language models run locally
            with Ollama, so your questions and the data stay on your own machine.
          </p>
        </div>
        <section>
          <h2 className="text-lg font-semibold tracking-tight">Four ways to organize the agents</h2>
          <p className="mt-1 text-muted-foreground">Ask the same question in each to see how they differ. You can also switch under the question box.</p>
          <ul className="mt-4 grid divide-y divide-border rounded-xl border border-border bg-card">
            {MODES.map((m) => (
              <li key={m} className="grid gap-x-6 gap-y-2 p-4 sm:grid-cols-[1fr_auto]">
                <div>
                  <h3 className="font-medium">{DESIGNS[m].name}</h3>
                  <p className="mt-1 text-sm leading-relaxed">{DESIGNS[m].how}</p>
                  <p className="mt-1 text-sm text-muted-foreground">Best for: {DESIGNS[m].best}</p>
                </div>
                {m === mode
                  ? <span className="inline-flex h-8 items-center gap-1.5 text-sm text-success"><Check className="size-4" aria-hidden />Selected</span>
                  : <Button variant="outline" onClick={() => { set({ mode: m }); navigate('/'); }} aria-label={`Use ${DESIGNS[m].name}`}>Use</Button>}
              </li>
            ))}
          </ul>
        </section>
        <section>
          <h2 className="text-lg font-semibold tracking-tight">Staying in control</h2>
          <ul className="mt-3 grid list-disc gap-2 pl-5 leading-relaxed marker:text-muted-foreground">
            <li>Every answer comes with its SQL. Open “How I got this” to see each step.</li>
            <li>Expensive queries wait for your approval. Switch on “Review SQL” to approve, edit or reject every query.</li>
            <li>“Mark as correct” saves the question and its query. The agents use it as an example for similar questions.</li>
            <li>Follow-up questions such as “and per store?” build on the same chat. Start a new chat for a new topic.</li>
            <li>Agents can make mistakes. Check the SQL before you rely on a number.</li>
          </ul>
        </section>
      </div>
    </div>
  );
}
