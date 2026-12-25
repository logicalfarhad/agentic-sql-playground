import type { ReactNode } from 'react';

// Renders the markdown the agents write: bold, italic, code, headings, lists and tables.
// It only builds React elements. Raw HTML, links and images stay plain text on purpose: an
// answer can quote text from the database, which must not be able to load or run anything.

const INLINE = /(`[^`\n]+`|\*\*(?=\S).+?\*\*|\*(?=\w)[^*\n]*[^\s*]\*(?!\w))/;

const inline = (text: string): ReactNode[] =>
  text.split(INLINE).map((part, i) => {
    if (i % 2 === 0) return part;
    if (part.startsWith('`')) return <code key={i}>{part.slice(1, -1)}</code>;
    if (part.startsWith('**')) return <strong key={i}>{inline(part.slice(2, -2))}</strong>;
    return <em key={i}>{inline(part.slice(1, -1))}</em>;
  });

const FENCE = /^\s*```/;
const HEADING = /^\s*#{1,6}\s+(.*?)\s*#*$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
const ITEM = /^(\s*)([-*+•]|\d+[.)])\s+(.*)$/;
const TABLE_RULE = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

const cells = (line: string) =>
  line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());

const isTable = (lines: string[], i: number) =>
  lines[i].includes('|') && i + 1 < lines.length && lines[i + 1].includes('|') && TABLE_RULE.test(lines[i + 1]);

const startsBlock = (lines: string[], i: number) =>
  !lines[i].trim() || FENCE.test(lines[i]) || HEADING.test(lines[i]) || RULE.test(lines[i]) ||
  ITEM.test(lines[i]) || isTable(lines, i);

const FOLD_ROWS = 6;

/** `foldTables`: the result panel below shows the same rows, so a long table starts closed. */
export function Markdown({ text, foldTables = false }: { text: string; foldTables?: boolean }) {
  const lines = text.split('\n');
  const blocks: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const key = i;
    const line = lines[i];
    const heading = HEADING.exec(line);
    if (!line.trim()) {
      i++;
    } else if (FENCE.test(line)) {
      const code = [];
      for (i++; i < lines.length && !FENCE.test(lines[i]); i++) code.push(lines[i]);
      i++; // the closing fence
      blocks.push(<pre key={key}>{code.join('\n')}</pre>);
    } else if (heading) {
      blocks.push(<p key={key}><strong>{inline(heading[1])}</strong></p>);
      i++;
    } else if (RULE.test(line)) {
      blocks.push(<hr key={key} />);
      i++;
    } else if (isTable(lines, i)) {
      const head = cells(line);
      const align = cells(lines[i + 1]).map((c) =>
        c.endsWith(':') ? (c.startsWith(':') ? 'center' as const : 'right' as const) : undefined);
      const rows: string[][] = [];
      for (i += 2; i < lines.length && lines[i].includes('|'); i++) rows.push(cells(lines[i]));
      const table = (
        <div key={key} className="markdown-table" tabIndex={0} role="region" aria-label="Table in the answer">
          <table>
            <thead><tr>{head.map((c, n) => <th key={n} style={{ textAlign: align[n] }}>{inline(c)}</th>)}</tr></thead>
            <tbody>
              {rows.map((row, r) => (
                <tr key={r}>{head.map((_, n) => <td key={n} style={{ textAlign: align[n] }}>{inline(row[n] ?? '')}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      blocks.push(foldTables && rows.length >= FOLD_ROWS ? (
        <details key={key}>
          <summary className="w-fit text-sm text-muted-foreground hover:text-foreground">Table from the answer ({rows.length} rows)</summary>
          {table}
        </details>
      ) : table);
    } else if (ITEM.test(line)) {
      // One list per run of the same kind; `start` keeps the numbers when a list is interrupted.
      const kind = (l: string) => (/\d/.test(ITEM.exec(l)![2]) ? 'ol' : 'ul');
      const List = kind(line);
      const items = [];
      for (; i < lines.length && ITEM.test(lines[i]) && kind(lines[i]) === List; i++) {
        const [, indent, , content] = ITEM.exec(lines[i])!;
        items.push(<li key={i} style={{ marginLeft: `${Math.floor(indent.length / 2)}em` }}>{inline(content)}</li>);
      }
      blocks.push(<List key={key} start={List === 'ol' ? parseInt(line, 10) : undefined}>{items}</List>);
    } else {
      const paragraph = [line];
      for (i++; i < lines.length && !startsBlock(lines, i); i++) paragraph.push(lines[i]);
      blocks.push(<p key={key}>{inline(paragraph.join('\n'))}</p>);
    }
  }
  return <div className="markdown">{blocks}</div>;
}
