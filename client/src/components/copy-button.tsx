import { Check, Copy } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import { copy } from '@/lib/clipboard';
import { Button } from './ui/button';
import { Tip } from './tip';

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
