import { Ellipsis, Pencil, Pin, PinOff, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { useStore, type Chat } from '@/lib/store';
import { cn } from '@/lib/utils';
import { Button } from './ui/button';
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from './ui/dialog';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from './ui/dropdown-menu';
import { Input } from './ui/input';

export function ChatMenu({ chat, onDelete, className }: { chat: Chat; onDelete: () => void; className?: string }) {
  const { renameChat, pinChat } = useStore.getState();
  const [renaming, setRenaming] = useState(false);
  const [title, setTitle] = useState(chat.title);
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon" aria-label={`Options for chat: ${chat.title}`} className={cn('text-muted-foreground', className)}><Ellipsis /></Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent className="w-40">
          <DropdownMenuItem onSelect={() => { setTitle(chat.title); setRenaming(true); }}><Pencil />Rename</DropdownMenuItem>
          <DropdownMenuItem onSelect={() => pinChat(chat.id, !chat.pinned)}>{chat.pinned ? <><PinOff />Unpin</> : <><Pin />Pin</>}</DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem variant="destructive" onSelect={onDelete}><Trash2 />Delete</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog open={renaming} onOpenChange={setRenaming}>
        <DialogContent>
          <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); if (title.trim()) { renameChat(chat.id, title.trim()); setRenaming(false); } }}>
            <DialogHeader>
              <DialogTitle>Rename chat</DialogTitle>
              <DialogDescription>The questions and answers stay the same.</DialogDescription>
            </DialogHeader>
            <Input value={title} maxLength={120} aria-label="Chat name" onChange={(e) => setTitle(e.target.value)} onFocus={(e) => e.target.select()} />
            <DialogFooter>
              <DialogClose asChild><Button type="button" variant="outline">Cancel</Button></DialogClose>
              <Button type="submit" disabled={!title.trim()}>Save</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
