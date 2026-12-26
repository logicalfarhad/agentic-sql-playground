const KEYWORDS =
  'select|from|where|and|or|not|in|is|null|as|on|join|left|right|inner|outer|full|cross|lateral|group|order|by|having|limit|offset|with|union|all|distinct|case|when|then|else|end|between|like|ilike|asc|desc|nulls|last|first|filter|over|partition|exists|interval|date|true|false|using|extract|cast';
const TOKEN = new RegExp(`('(?:[^']|'')*')|(--[^\\n]*)|("(?:[^"])*")|\\b(\\d+(?:\\.\\d+)?)\\b|\\b(${KEYWORDS})\\b`, 'gi');

export type SqlToken = { text: string; kind: 'plain' | 'string' | 'comment' | 'number' | 'keyword' };

export function tokenize(sql: string): SqlToken[] {
  const out: SqlToken[] = [];
  let at = 0;
  for (const m of sql.matchAll(TOKEN)) {
    if (m.index > at) out.push({ text: sql.slice(at, m.index), kind: 'plain' });
    const kind = m[1] ? 'string' : m[2] ? 'comment' : m[3] ? 'plain' : m[4] ? 'number' : 'keyword';
    out.push({ text: m[0], kind });
    at = m.index + m[0].length;
  }
  if (at < sql.length) out.push({ text: sql.slice(at), kind: 'plain' });
  return out;
}

const BREAK = /^(?:(?:left|right|full|inner|cross)\s+(?:outer\s+)?join|join|from|where|group\s+by|having|order\s+by|limit|union)\b/i;

/** Put the clauses of a one-line query on their own lines. Only whitespace changes. */
export function formatSql(sql: string): string {
  // A line comment ends at the line break, so moving breaks could change the query.
  if (sql.includes('\n') || sql.includes('--')) return sql.trim();
  let out = '';
  let depth = 0;
  for (let i = 0; i < sql.length; ) {
    const quoted = /^(?:'(?:[^']|'')*'|"[^"]*")/.exec(sql.slice(i));
    if (quoted) {
      out += quoted[0];
      i += quoted[0].length;
      continue;
    }
    if (sql[i] === '(') depth++;
    if (sql[i] === ')') depth--;
    const clause = depth === 0 && /\s/.test(sql[i - 1] ?? '') ? BREAK.exec(sql.slice(i)) : null;
    if (clause) {
      out = `${out.trimEnd()}\n${clause[0]}`;
      i += clause[0].length;
    } else {
      out += sql[i++];
    }
  }
  return out.trim();
}
