import { Database, Info, Monitor, Moon, Plus, Sun, Trash2 } from 'lucide-react';
import { ToggleGroup } from 'radix-ui';
import { NavLink, useNavigate, useParams } from 'react-router';
import { toast } from 'sonner';
import { useStore, type Chat, type Theme } from '@/lib/store';
import { cn, newId } from '@/lib/utils';
import { Button, Tip } from './ui/controls';

const ITEM = 'flex min-h-9 min-w-0 items-center gap-2.5 rounded-lg px-2.5 text-sm transition-colors hover:bg-hover pointer-coarse:min-h-11 [&_svg]:size-4 [&_svg]:shrink-0';

function group(chats: Chat[]) {
  const today = new Date().setHours(0, 0, 0, 0);
  const week = today - 6 * 86_400_000;
  return [
    { name: 'Today', chats: chats.filter((c) => c.updatedAt >= today) },
    { name: 'Last 7 days', chats: chats.filter((c) => c.updatedAt < today && c.updatedAt >= week) },
    { name: 'Older', chats: chats.filter((c) => c.updatedAt < week) },
  ].filter((g) => g.chats.length);
}

export function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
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
      <Button size="md" className="w-full justify-start px-2.5" onClick={() => { navigate(`/chat/${newId()}`); onNavigate?.(); }}><Plus />New chat</Button>

      <nav aria-label="Chats" className="-mx-1 min-h-0 flex-1 overflow-y-auto px-1">
        {group(chats).map((g) => (
          <section key={g.name} className="mb-4">
            <h2 className="px-2.5 pb-1 text-xs font-medium text-muted">{g.name}</h2>
            <ul>
              {g.chats.map((c) => (
                <li key={c.id} className="group relative">
                  <NavLink to={`/chat/${c.id}`} onClick={onNavigate}
                    className={({ isActive }) => cn(ITEM, 'pr-9 pointer-coarse:pr-12', isActive && 'bg-hover font-medium')}>
                    <span className="truncate">{c.title}</span>
                    {c.turns.some((t) => t.status === 'pending') && <span className="size-1.5 shrink-0 animate-pulse rounded-full bg-accent" role="img" aria-label="Working" />}
                  </NavLink>
                  <Button variant="ghost" size="icon" aria-label={`Delete chat: ${c.title}`} onClick={() => remove(c)}
                    className="absolute top-0.5 right-0.5 opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 pointer-coarse:top-0 pointer-coarse:opacity-100"><Trash2 /></Button>
                </li>
              ))}
            </ul>
          </section>
        ))}
        {!chats.length && <p className="px-2.5 text-sm text-muted">Your chats appear here. They are saved in this browser only.</p>}
      </nav>

      <nav aria-label="Pages" className="grid gap-0.5 border-t border-line pt-3">
        {([['/data', 'Data', Database], ['/about', 'How it works', Info]] as const).map(([to, label, Icon]) => (
          <NavLink key={to} to={to} onClick={onNavigate} className={({ isActive }) => cn(ITEM, isActive && 'bg-hover font-medium')}><Icon />{label}</NavLink>
        ))}
        <ToggleGroup.Root type="single" value={theme} aria-label="Theme" className="mt-2 flex w-fit rounded-lg bg-hover p-0.5"
          onValueChange={(v) => v && set({ theme: v as Theme })}>
          {([['system', 'System theme', Monitor], ['light', 'Light theme', Sun], ['dark', 'Dark theme', Moon]] as const).map(([v, label, Icon]) => (
            <Tip key={v} label={label}>
              <span>
                <ToggleGroup.Item value={v} aria-label={label}
                  className="flex h-7 w-9 items-center justify-center rounded-md text-muted transition-colors hover:text-ink data-[state=on]:bg-panel data-[state=on]:text-ink pointer-coarse:size-11">
                  <Icon className="size-4" />
                </ToggleGroup.Item>
              </span>
            </Tip>
          ))}
        </ToggleGroup.Root>
      </nav>
    </div>
  );
}
