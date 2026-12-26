import { ClipboardCopy, Download, FileSpreadsheet, ImageDown } from 'lucide-react';
import type { RefObject } from 'react';
import { toast } from 'sonner';
import type { Row } from '@/lib/api';
import { copy } from '@/lib/clipboard';
import { chartToPng, download, fileName, toCsv, toTsv } from '@/lib/export';
import { Button } from './ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from './ui/dropdown-menu';

export function ExportMenu({ rows, hiddenRows = 0, truncated, title, chart }:
  { rows: Row[]; hiddenRows?: number; truncated?: boolean; title: string; chart: RefObject<HTMLElement | null> | null }) {
  const saveChart = async () => {
    try {
      const figure = chart?.current?.querySelector('figure');
      if (!figure) throw new Error('no chart');
      download(await chartToPng(figure), 'image/png', fileName(title, 'png'));
    } catch {
      toast.error('Could not save the chart as an image.');
    }
  };
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="sm" className="text-muted-foreground"><Download />Export</Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-60">
        {hiddenRows > 0 && (
          <DropdownMenuLabel className="font-normal text-muted-foreground">
            Only the first {rows.length} of {(rows.length + hiddenRows).toLocaleString('en-US')} rows are still saved here. Ask again to export all of them.
          </DropdownMenuLabel>
        )}
        {truncated && !hiddenRows && (
          <DropdownMenuLabel className="font-normal text-muted-foreground">
            Only the first {rows.length} rows. The full result has more: ask a narrower question to get all of them.
          </DropdownMenuLabel>
        )}
        {/* The byte order mark makes Excel read the file as UTF-8. */}
        <DropdownMenuItem onSelect={() => download(`\ufeff${toCsv(rows)}`, 'text/csv;charset=utf-8', fileName(title, 'csv'))}><FileSpreadsheet />Download as CSV</DropdownMenuItem>
        <DropdownMenuItem onSelect={() => copy(toTsv(rows)).then(() => toast.success('Table copied'), () => toast.error('Could not copy the table.'))}><ClipboardCopy />Copy table</DropdownMenuItem>
        {chart && <DropdownMenuItem onSelect={saveChart}><ImageDown />Save chart as image</DropdownMenuItem>}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
