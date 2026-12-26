import { Database } from 'lucide-react';
import { useLocation, useParams } from 'react-router';
import { Badge } from './ui/badge';
import { useStore } from '@/lib/store';

const PAGES: Record<string, string> = { '/data': 'Data', '/about': 'How it works' };

/** Where you are, and which data the agents work on. Desktop only: phones have the menu bar. */
export function TopBar() {
  const { pathname } = useLocation();
  const { chatId } = useParams();
  const chat = useStore((s) => s.chats.find((c) => c.id === chatId));
  return (
    <header className="hidden h-14 shrink-0 items-center justify-between gap-6 border-b border-border px-6 md:flex">
      <div className="truncate text-sm font-medium">{PAGES[pathname] ?? chat?.title ?? 'New chat'}</div>
      <Badge variant="outline" className="text-muted-foreground"><Database data-icon="inline-start" aria-hidden />Pagila, read-only</Badge>
    </header>
  );
}
