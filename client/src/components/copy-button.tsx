import { Check, Copy } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import { Button } from './ui/button';
import { Tip } from './tip';

async function copy(text: string) {
  if (navigator.clipboard) return navigator.clipboard.writeText(text);
  // Plain http on another host: the clipboard API doesn't exist there.
  const area = document.createElement('textarea');
  area.value = text;
  document.body.append(area);
  area.select();
  const ok = document.execCommand('copy');
  area.remove();
  if (!ok) throw new Error('copy failed');
}

export function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false);
  return (
    <Tip label={done ? 'Copied' : label}>
      <Button variant="ghost" size="icon" aria-label={label} className="text-muted-foreground"
        onClick={() =>
          copy(text).then(
            () => {
              setDone(true);
              setTimeout(() => setDone(false), 1500);
            },
            () => toast.error('Could not copy. Select the text and copy it yourself.'),
          )}>
        {done ? <Check className="text-success" /> : <Copy />}
      </Button>
    </Tip>
  );
}
