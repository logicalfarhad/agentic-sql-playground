import { Check } from 'lucide-react';
import { useNavigate } from 'react-router';
import { PageHeader } from '@/components/page-header';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardAction, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { DESIGNS, MODES } from '@/lib/designs';
import { useStore } from '@/lib/store';
import { cn } from '@/lib/utils';

export function AboutPage() {
  const { mode, set } = useStore();
  const navigate = useNavigate();
  return (
    <div className="relative h-full overflow-y-auto">
      <div className="mx-auto grid max-w-5xl gap-10 px-4 py-8 sm:px-6">
        <PageHeader title="How it works">
          You ask a question. Agents find the right tables, write a SQL query, run it and check the numbers before you see them. The language models run locally
          with Ollama, so your questions and the data stay on your own machine.
        </PageHeader>
        <section>
          <h2 className="text-lg font-semibold tracking-tight">Four ways to organize the agents</h2>
          <p className="mt-1 text-muted-foreground">Ask the same question in each to see how they differ. You can also switch under the question box.</p>
          <ul className="mt-4 grid gap-4 sm:grid-cols-2">
            {MODES.map((m) => (
              <li key={m}>
                <Card className={cn('h-full', m === mode && 'ring-2 ring-primary')}>
                  <CardHeader>
                    <CardTitle className="font-semibold"><h3>{DESIGNS[m].name}</h3></CardTitle>
                    {m === mode && <CardAction><Badge className="bg-primary-soft text-primary"><Check data-icon="inline-start" aria-hidden />Selected</Badge></CardAction>}
                  </CardHeader>
                  <CardContent className="grid flex-1 content-start gap-2 leading-relaxed">
                    <p>{DESIGNS[m].how}</p>
                    <p className="text-muted-foreground">Best for: {DESIGNS[m].best}</p>
                  </CardContent>
                  {m !== mode && <CardContent><Button variant="outline" onClick={() => { set({ mode: m }); navigate('/'); }} aria-label={`Use ${DESIGNS[m].name}`}>Use</Button></CardContent>}
                </Card>
              </li>
            ))}
          </ul>
        </section>
        <section>
          <h2 className="text-lg font-semibold tracking-tight">Staying in control</h2>
          <ul className="mt-3 grid max-w-2xl list-disc gap-2 pl-5 leading-relaxed marker:text-muted-foreground">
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
