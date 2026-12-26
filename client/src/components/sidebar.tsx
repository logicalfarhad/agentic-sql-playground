import { Database, Info, Monitor, Moon, Plus, Search, Sun } from 'lucide-react';
import { NavLink, useNavigate, useParams } from 'react-router';
import { toast } from 'sonner';
import { useStore, type Chat, type Theme } from '@/lib/store';
import { cn, newId } from '@/lib/utils';
import { ChatMenu } from './chat-menu';
import { SHORTCUT } from './command-menu';
import { Button } from './ui/button';
import { Tip } from './tip';
import { ToggleGroup, ToggleGroupItem } from './ui/toggle-group';

const ITEM = 'flex min-h-9 min-w-0 items-center gap-2.5 rounded-md px-2.5 text-sm transition-colors hover:bg-muted pointer-coarse:min-h-11 [&_svg]:size-4 [&_svg]:shrink-0';

function group(all: Chat[]) {
  const today = new Date().setHours(0, 0, 0, 0);
  const week = today - 6 * 86_400_000;
  const chats = all.filter((c) => !c.pinned);
  return [
    { name: 'Pinned', chats: all.filter((c) => c.pinned) },
    { name: 'Today', chats: chats.filter((c) => c.updatedAt >= today) },
    { name: 'Last 7 days', chats: chats.filter((c) => c.updatedAt < today && c.updatedAt >= week) },
    { name: 'Older', chats: chats.filter((c) => c.updatedAt < week) },
  ].filter((g) => g.chats.length);
}

export function Sidebar({ onNavigate, onSearch }: { onNavigate?: () => void; onSearch: () => void }) {
  const { chats, theme, set, removeChat, restoreChat } = useStore();
  const navigate = useNavigate();
  const { chatId } = useParams();

  const remove = (chat: Chat) => {
    removeChat(chat.id);
    if (chat.id === chatId) navigate('/');
    toast('Chat deleted', { description: chat.title, action: { label: 'Undo', onClick: () => restoreChat(chat) } });
  };

  return (
    <div className="flex h-full flex-col gap-4 bg-sidebar p-3">
      <div className="px-2.5 pt-2 text-[15px] font-semibold tracking-tight">LLM Insight Expert</div>
      <Button variant="outline" size="lg" className="w-full justify-start bg-card px-2.5 shadow-xs" onClick={() => { navigate(`/chat/${newId()}`); onNavigate?.(); }}><Plus />New chat</Button>
      <button type="button" onClick={() => { onNavigate?.(); onSearch(); }} className={cn(ITEM, '-mt-2 text-muted-foreground')}>
        <Search />Search<kbd className="ml-auto rounded border border-border bg-card px-1.5 py-0.5 font-sans text-[11px] pointer-coarse:hidden">{SHORTCUT}</kbd>
      </button>

      <nav aria-label="Chats" className="-mx-1 min-h-0 flex-1 overflow-y-auto px-1">
        {group(chats).map((g) => (
          <section key={g.name} className="mb-4">
            <h2 className="px-2.5 pb-1 text-xs font-medium text-muted-foreground">{g.name}</h2>
            <ul>
              {g.chats.map((c) => (
                <li key={c.id} className="group relative">
                  <NavLink to={`/chat/${c.id}`} onClick={onNavigate}
                    className={({ isActive }) => cn(ITEM, 'pr-9 pointer-coarse:pr-12', isActive && 'bg-primary-soft font-medium text-primary hover:bg-primary-soft')}>
                    <span className="truncate">{c.title}</span>
                    {c.turns.some((t) => t.status === 'pending') && <span className="size-1.5 shrink-0 animate-pulse rounded-full bg-primary" role="img" aria-label="Working" />}
                  </NavLink>
                  <ChatMenu chat={c} onDelete={() => remove(c)}
                    className="absolute top-0.5 right-0.5 opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 aria-expanded:opacity-100 pointer-coarse:top-0 pointer-coarse:opacity-100" />
                </li>
              ))}
            </ul>
          </section>
        ))}
        {!chats.length && <p className="px-2.5 text-sm text-muted-foreground">Your chats appear here. They are saved in this browser only.</p>}
      </nav>

      <nav aria-label="Pages" className="grid gap-0.5 border-t border-border pt-3">
        {([['/data', 'Data', Database], ['/about', 'How it works', Info]] as const).map(([to, label, Icon]) => (
          <NavLink key={to} to={to} onClick={onNavigate} className={({ isActive }) => cn(ITEM, isActive && 'bg-primary-soft font-medium text-primary hover:bg-primary-soft')}><Icon />{label}</NavLink>
        ))}
        <ToggleGroup type="single" value={theme} aria-label="Theme" size="sm" spacing={0} className="mt-2 bg-muted p-0.5"
          onValueChange={(v) => v && set({ theme: v as Theme })}>
          {([['system', 'System theme', Monitor], ['light', 'Light theme', Sun], ['dark', 'Dark theme', Moon]] as const).map(([v, label, Icon]) => (
            <Tip key={v} label={label}>
              <span>
                <ToggleGroupItem value={v} aria-label={label} className="rounded-md! px-2.5! text-muted-foreground data-[state=on]:bg-card data-[state=on]:text-foreground">
                  <Icon />
                </ToggleGroupItem>
              </span>
            </Tip>
          ))}
        </ToggleGroup>
      </nav>
    </div>
  );
}
