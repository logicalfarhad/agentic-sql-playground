import { ChartLine, Film, MapPin, Tags } from 'lucide-react';
import { useEffect, useMemo, useRef } from 'react';
import { useNavigate, useParams } from 'react-router';
import { Composer } from '@/components/composer';
import { Turn } from '@/components/turn';
import { Card, CardDescription } from '@/components/ui/card';
import { DESIGNS } from '@/lib/designs';
import { useStore } from '@/lib/store';
import { newId } from '@/lib/utils';

const EXAMPLES = [
  { icon: Film, topic: 'Films', text: 'Which films are rented the most? Show me the top 10' },
  { icon: ChartLine, topic: 'Revenue', text: 'Draw a chart of monthly revenue in 2025' },
  { icon: MapPin, topic: 'Customers', text: 'Which countries have the most customers? Show the top 10' },
  { icon: Tags, topic: 'Categories', text: 'Which film categories earn the most, and what stands out?' },
];

export function ChatPage() {
  const params = useParams();
  // A new id each time the start page opens, so it never shows the chat that was open before.
  const freshId = useMemo(newId, [params.chatId]);
  const chatId = params.chatId ?? freshId;
  const navigate = useNavigate();
  const chat = useStore((s) => s.chats.find((c) => c.id === chatId));
  const mode = useStore((s) => s.mode);
  const ask = useStore((s) => s.ask);
  const scroller = useRef<HTMLDivElement>(null);
  const turns = chat?.turns ?? [];
  const last = turns.at(-1);
  const busy = last?.status === 'pending';

  // Show the newest question at the top when it is asked, and again when its answer arrives.
  useEffect(() => {
    if (last) scroller.current?.querySelector(`[data-turn="${last.id}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, [last?.id, last?.status]);

  const submit = (question: string) => {
    void ask(chatId, question);
    if (!params.chatId) navigate(`/chat/${chatId}`, { replace: true });
  };

  // Each agent design keeps its own memory of a chat (backend/app/main.py, _graph_for).
  const notice = last && !turns.some((t) => t.mode === mode)
    ? `${DESIGNS[mode].name} hasn’t seen the earlier questions in this chat, so ask it a complete question.`
    : undefined;
  const composer = <Composer key={chatId} busy={busy} onAsk={submit} lastQuestion={last?.question} notice={notice} />;

  if (!turns.length) {
    return (
      <div className="relative h-full overflow-y-auto">
        <div className="mx-auto flex min-h-full max-w-3xl flex-col justify-center gap-8 px-4 py-10 sm:px-6">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-balance sm:text-3xl">What do you want to know?</h1>
            <p className="mt-2 max-w-xl leading-relaxed text-muted-foreground">Ask the DVD rental database in plain language. The agents write the SQL, run it and show you how they got the answer.</p>
          </div>
          {composer}
          <ul className="grid gap-3 sm:grid-cols-2" aria-label="Example questions">
            {EXAMPLES.map(({ icon: Icon, topic, text }) => (
              <li key={text}>
                {/* The button covers the whole card; a card can't go inside a button. */}
                <Card className="relative h-full gap-1.5 px-(--card-spacing) transition-colors hover:bg-muted/50 has-focus-visible:ring-2 has-focus-visible:ring-ring">
                  <CardDescription className="flex items-center gap-2 text-xs font-medium"><Icon className="size-3.5" aria-hidden />{topic}</CardDescription>
                  <button type="button" onClick={() => submit(text)} className="text-left leading-relaxed outline-none after:absolute after:inset-0">{text}</button>
                </Card>
              </li>
            ))}
          </ul>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <h1 className="sr-only">{chat!.title}</h1>
      <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto [scrollbar-gutter:stable_both-edges]">
        <div className="mx-auto grid max-w-3xl gap-12 px-4 pt-8 pb-16 sm:px-6">
          {turns.map((t) => <Turn key={t.id} chatId={chatId} turn={t} isLast={t === last} />)}
        </div>
      </div>
      <div className="mx-auto w-full max-w-3xl px-4 pb-4 sm:px-6">
        {composer}
        <p className="mt-2 hidden text-center text-xs text-muted-foreground sm:block">Agents can make mistakes. Check the SQL before you rely on a number.</p>
      </div>
    </div>
  );
}
