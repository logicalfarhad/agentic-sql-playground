import { Bot, Database, Info, MessageSquare, Monitor, Moon, Plus, Sun, Table2 } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router';
import { toast } from 'sonner';
import { api } from '@/lib/api';
import { DESIGNS, MODES } from '@/lib/designs';
import { useStore, type Theme } from '@/lib/store';
import { newId } from '@/lib/utils';
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from './ui/command';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from './ui/dialog';

const THEMES = [['system', 'System theme', Monitor], ['light', 'Light theme', Sun], ['dark', 'Dark theme', Moon]] as const;

export const SHORTCUT = /Mac|iPhone|iPad/.test(navigator.userAgent) ? '⌘K' : 'Ctrl K';

// Every typed word must appear. The default also matches scattered letters, which finds too much.
const matches = (_: string, search: string, keywords: string[] = []) => {
  const text = keywords.join(' ').toLowerCase();
  return search.toLowerCase().split(/\s+/).every((word) => text.includes(word)) ? 1 : 0;
};

/** Ctrl+K: go to a chat, page or table, or change a setting, from the keyboard.
    Not shadcn's CommandDialog: it leaves its hidden title on the page while the dialog is closed. */
export function CommandMenu({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const { chats, mode, theme, set } = useStore();
  const [tables, setTables] = useState<string[]>([]);
  const navigate = useNavigate();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() === 'k' && (e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        onOpenChange(!open);
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open, onOpenChange]);

  // Without the tables the rest still works, and the Data page explains the error.
  useEffect(() => {
    if (open && !tables.length) api.schema().then((s) => setTables(s.map((t) => t.table)), () => {});
  }, [open, tables.length]);

  const run = (action: () => void) => () => { onOpenChange(false); action(); };
  const go = (to: string) => run(() => navigate(to));

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent showCloseButton={false} className="top-[15vh] translate-y-0 overflow-hidden p-0 sm:max-w-lg **:data-[slot=input-group]:border-transparent **:data-[slot=input-group]:bg-transparent">
        <DialogTitle className="sr-only">Search</DialogTitle>
        <DialogDescription className="sr-only">Find a chat, page or table, or change a setting.</DialogDescription>
        <Command filter={matches} label="Search">
          <CommandInput placeholder="Search chats, tables and settings" />
          <CommandList className="max-h-[50vh]">
            <CommandEmpty>Nothing found.</CommandEmpty>
            <CommandGroup heading="Go to">
              <CommandItem value="new" keywords={['New chat']} onSelect={go(`/chat/${newId()}`)}><Plus />New chat</CommandItem>
              <CommandItem value="data" keywords={['Data tables']} onSelect={go('/data')}><Database />Data</CommandItem>
              <CommandItem value="about" keywords={['How it works']} onSelect={go('/about')}><Info />How it works</CommandItem>
            </CommandGroup>
            {chats.length > 0 && (
              <CommandGroup heading="Chats">
                {chats.map((c) => (
                  <CommandItem key={c.id} value={c.id} keywords={[c.title, 'chat']} onSelect={go(`/chat/${c.id}`)}><MessageSquare /><span className="truncate">{c.title}</span></CommandItem>
                ))}
              </CommandGroup>
            )}
            <CommandGroup heading="Agent design">
              {MODES.map((m) => (
                <CommandItem key={m} value={`mode-${m}`} keywords={['Agent design', DESIGNS[m].name]} data-checked={m === mode}
                  onSelect={run(() => { set({ mode: m }); toast.success(`Agent design: ${DESIGNS[m].name}`); })}><Bot />{DESIGNS[m].name}</CommandItem>
              ))}
            </CommandGroup>
            <CommandGroup heading="Theme">
              {THEMES.map(([value, label, Icon]) => (
                <CommandItem key={value} value={`theme-${value}`} keywords={[label]} data-checked={value === theme} onSelect={run(() => set({ theme: value as Theme }))}><Icon />{label}</CommandItem>
              ))}
            </CommandGroup>
            {tables.length > 0 && (
              <CommandGroup heading="Tables">
                {tables.map((t) => <CommandItem key={t} value={`table-${t}`} keywords={[t, 'table']} onSelect={go(`/data?table=${t}`)}><Table2 />{t}</CommandItem>)}
              </CommandGroup>
            )}
          </CommandList>
        </Command>
      </DialogContent>
    </Dialog>
  );
}
