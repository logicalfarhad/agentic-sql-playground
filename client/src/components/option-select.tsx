import { cn } from '@/lib/utils';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';

type Option = { value: string; label: string; hint?: string };

/** A quiet, borderless select for toolbars, with an optional hint under each option. */
export function OptionSelect({ label, value, options, onChange, prefix, className }:
  { label: string; value: string; options: Option[]; onChange: (v: string) => void; prefix?: string; className?: string }) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger aria-label={label} className={cn('min-w-0 border-transparent hover:bg-muted data-open:bg-muted dark:bg-transparent dark:hover:bg-muted', className)}>
        {prefix && <span className="text-muted-foreground">{prefix}</span>}
        <SelectValue>{options.find((o) => o.value === value)?.label}</SelectValue>
      </SelectTrigger>
      <SelectContent position="popper" align="start" collisionPadding={12} className="p-1">
        {options.map((o) => (
          <SelectItem key={o.value} value={o.value} textValue={o.label} className="cursor-pointer py-1.5 pl-2">
            <span className="grid">
              {o.label}
              {o.hint && <span className="text-xs text-muted-foreground">{o.hint}</span>}
            </span>
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
