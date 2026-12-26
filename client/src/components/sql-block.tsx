import { useMemo } from 'react';
import { cn } from '@/lib/utils';
import { formatSql, tokenize } from '@/lib/sql';
import { CopyButton } from './copy-button';

const KIND = {
  plain: '',
  keyword: 'text-primary font-medium',
  string: 'text-success',
  number: 'text-warning',
  comment: 'text-muted-foreground italic',
};

export function SqlBlock({ sql, className }: { sql: string; className?: string }) {
  const text = useMemo(() => formatSql(sql), [sql]);
  return (
    <div className={cn('relative', className)}>
      <pre tabIndex={0} aria-label="SQL query" className="overflow-x-auto p-4 pr-14 font-mono text-[13px] leading-relaxed">
        <code>{tokenize(text).map((t, i) => <span key={i} className={KIND[t.kind]}>{t.text}</span>)}</code>
      </pre>
      <div className="absolute top-2 right-2"><CopyButton text={text} label="Copy SQL" /></div>
    </div>
  );
}
