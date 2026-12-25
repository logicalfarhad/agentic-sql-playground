// Shared controls: Radix behaviour (focus, keyboard, screen readers) with this app's tokens.
import { Check, ChevronDown } from 'lucide-react';
import { Select as S, Switch as Sw, Tooltip as T } from 'radix-ui';
import type { ComponentProps, ReactNode } from 'react';
import { cn } from '@/lib/utils';

const VARIANTS = {
  primary: 'bg-accent text-on-accent hover:bg-accent-hover',
  outline: 'border border-line-strong/60 bg-panel hover:bg-hover',
  ghost: 'text-muted hover:bg-hover hover:text-ink',
};
const SIZES = { sm: 'h-8 px-3 text-sm', md: 'h-10 px-4 text-sm', icon: 'size-8' };

export function Button({ variant = 'outline', size = 'sm', className, ...props }:
  ComponentProps<'button'> & { variant?: keyof typeof VARIANTS; size?: keyof typeof SIZES }) {
  return (
    <button
      type="button"
      className={cn(
        'inline-flex shrink-0 items-center justify-center gap-2 rounded-lg font-medium whitespace-nowrap transition-colors disabled:pointer-events-none disabled:opacity-50 pointer-coarse:min-h-11 [&_svg]:size-4 [&_svg]:shrink-0',
        size === 'icon' && 'pointer-coarse:min-w-11',
        VARIANTS[variant], SIZES[size], className,
      )}
      {...props}
    />
  );
}

export function Tip({ label, side = 'top', children }: { label: string; side?: 'top' | 'right' | 'bottom'; children: ReactNode }) {
  return (
    <T.Root>
      <T.Trigger asChild>{children}</T.Trigger>
      <T.Portal>
        <T.Content side={side} sideOffset={6} className="z-50 max-w-64 animate-fade rounded-md bg-ink px-2.5 py-1.5 text-xs text-bg">
          {label}
        </T.Content>
      </T.Portal>
    </T.Root>
  );
}

type Option = { value: string; label: string; hint?: string };

export function Select({ label, value, options, onChange, className, prefix }:
  { label: string; value: string; options: Option[]; onChange: (v: string) => void; className?: string; prefix?: string }) {
  return (
    <S.Root value={value} onValueChange={onChange}>
      <S.Trigger
        aria-label={label}
        className={cn('inline-flex h-8 min-w-0 items-center gap-1.5 rounded-lg px-2.5 text-sm transition-colors hover:bg-hover data-[state=open]:bg-hover pointer-coarse:min-h-11', className)}
      >
        {prefix && <span className="text-muted">{prefix}</span>}
        <span className="truncate"><S.Value placeholder="…">{options.find((o) => o.value === value)?.label}</S.Value></span>
        <S.Icon asChild><ChevronDown className="size-3.5 shrink-0 text-muted" /></S.Icon>
      </S.Trigger>
      <S.Portal>
        <S.Content position="popper" sideOffset={6} collisionPadding={12}
          className="z-50 max-h-(--radix-select-content-available-height) min-w-(--radix-select-trigger-width) animate-fade overflow-hidden rounded-xl border border-line bg-panel p-1 shadow-lg shadow-black/10">
          <S.Viewport>
            {options.map((o) => (
              <S.Item key={o.value} value={o.value}
                className="relative flex cursor-pointer flex-col rounded-lg py-2 pr-9 pl-3 text-sm outline-none select-none data-highlighted:bg-hover">
                <S.ItemText>{o.label}</S.ItemText>
                {o.hint && <span className="text-xs text-muted">{o.hint}</span>}
                <S.ItemIndicator className="absolute top-2.5 right-3"><Check className="size-4 text-accent" /></S.ItemIndicator>
              </S.Item>
            ))}
          </S.Viewport>
        </S.Content>
      </S.Portal>
    </S.Root>
  );
}

export function Switch({ checked, onChange, children }: { checked: boolean; onChange: (v: boolean) => void; children: ReactNode }) {
  return (
    <label className="inline-flex h-8 cursor-pointer items-center gap-2 rounded-lg px-2.5 text-sm whitespace-nowrap transition-colors hover:bg-hover pointer-coarse:min-h-11">
      <Sw.Root checked={checked} onCheckedChange={onChange}
        className="h-4.5 w-8 shrink-0 rounded-full bg-line-strong transition-colors data-[state=checked]:bg-accent">
        <Sw.Thumb className="block size-3.5 translate-x-0.5 rounded-full bg-panel transition-transform data-[state=checked]:translate-x-4" />
      </Sw.Root>
      {children}
    </label>
  );
}
