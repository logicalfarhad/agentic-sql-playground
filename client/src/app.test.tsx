import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ChatResponse } from './lib/api';
import { App } from './app';
import { useStore } from './lib/store';

const base: ChatResponse = {
  query: 'There are **178 films**.', queryResult: [{ rating: 'G', films: 178 }, { rating: 'PG', films: 194 }],
  sql: 'SELECT rating, COUNT(*) AS films FROM film GROUP BY rating', trace: [{ tool: 'run_sql', args: {}, ok: true }],
  examples: [], route: ['sql_agent'], mode: 'supervisor', chart: null, plan: null, model: 'small', thread_id: 't',
  checkpoint_id: 'c1', status: 'done', interrupt: null,
};
type Reply = { status?: number; body: unknown; html?: boolean };
let replies: Record<string, Reply | (() => Promise<Reply>)>;
let calls: { path: string; body: any }[];

beforeEach(() => {
  localStorage.clear();
  location.hash = '#/';
  useStore.setState({ chats: [], draft: '', mode: 'supervisor', model: '', reviewSql: false });
  calls = [];
  replies = { '/api/models': { body: { models: ['small', 'big'], default: 'small' } }, '/api/chat': { body: base } };
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    calls.push({ path, body: init?.body ? JSON.parse(init.body as string) : null });
    const r = replies[path];
    const { status = 200, body, html } = typeof r === 'function' ? await r() : r;
    return new Response(html ? String(body) : JSON.stringify(body), { status });
  });
});

const ask = async (text: string) => {
  await screen.findByRole('combobox', { name: 'Language model' });
  await userEvent.type(screen.getByRole('textbox', { name: 'Your question' }), `${text}{Enter}`);
};

test('asks, shows the answer with its result, and keeps the thread for a follow-up', async () => {
  render(<App />);
  await ask('How many films?');
  expect(await screen.findByText('178 films')).toBeInTheDocument();
  expect(screen.getByRole('cell', { name: '194' })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'How many films?' })).toHaveAttribute('aria-current', 'page');
  await ask('And PG?');
  await waitFor(() => expect(calls.filter((c) => c.path === '/api/chat')).toHaveLength(2));
  const [first, second] = calls.filter((c) => c.path === '/api/chat').map((c) => c.body);
  expect(first).toMatchObject({ query: 'How many films?', mode: 'supervisor', model: 'small', review_sql: false });
  expect(second.thread_id).toBe(first.thread_id);
  expect(second.user_id).toBe(first.user_id);
});

test('an edited query is sent as an edit', async () => {
  replies['/api/chat'] = { body: { ...base, query: '', queryResult: false, sql: null, status: 'interrupted', interrupt: { id: 'i1', type: 'sql_approval', sql: 'SELECT 1', reason: 'You asked.' } } };
  replies['/api/resume'] = { body: base };
  render(<App />);
  await ask('Count');
  const card = await screen.findByRole('region', { name: 'The agent needs your answer' });
  await userEvent.type(within(card).getByRole('textbox', { name: 'SQL query' }), '0');
  await userEvent.click(within(card).getByRole('button', { name: 'Run edited query' }));
  expect(await screen.findByText('178 films')).toBeInTheDocument();
  expect(calls.at(-1)).toMatchObject({ path: '/api/resume', body: { interrupt_id: 'i1', value: { action: 'edit', sql: 'SELECT 10' } } });
});

test('a proxy error page becomes a readable message with a retry', async () => {
  replies['/api/chat'] = { status: 504, body: '<html>Gateway Time-out</html>', html: true };
  render(<App />);
  await ask('Slow one');
  expect(await screen.findByRole('alert')).toHaveTextContent('The answer took too long');
  replies['/api/chat'] = { body: base };
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByText('178 films')).toBeInTheDocument();
});

test('an answer arrives in its own chat after switching to another', async () => {
  let finish!: (r: Reply) => void;
  replies['/api/chat'] = () => new Promise((resolve) => (finish = resolve));
  render(<App />);
  await ask('Slow question');
  await screen.findByText('Working on it');
  await userEvent.click(screen.getAllByRole('button', { name: 'New chat' })[0]);
  expect(await screen.findByRole('heading', { name: 'What do you want to know?' })).toBeInTheDocument();
  await act(async () => finish({ body: base }));
  expect(screen.queryByText('178 films')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('link', { name: /Slow question/ }));
  expect(await screen.findByText('178 films')).toBeInTheDocument();
});

test('a reload keeps the chats and ends a request that was still running', async () => {
  localStorage.setItem('chats', JSON.stringify({
    version: 1,
    state: { chats: [{ id: 'a', title: 'Old', updatedAt: Date.now(), turns: [{ id: 't', question: 'Old', mode: 'supervisor', model: 'small', startedAt: 1, status: 'pending' }] }] },
  }));
  await useStore.persist.rehydrate();
  location.hash = '#/chat/a';
  render(<App />);
  expect(await screen.findByRole('alert')).toHaveTextContent('The page was reloaded');
});

test('a deleted chat can be restored', async () => {
  render(<App />);
  await ask('Keep me');
  await screen.findByText('178 films');
  await userEvent.click(screen.getByRole('button', { name: 'Options for chat: Keep me' }));
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }));
  expect(screen.queryByRole('link', { name: 'Keep me' })).not.toBeInTheDocument();
  await userEvent.click(await screen.findByRole('button', { name: 'Undo' }));
  expect(await screen.findByRole('link', { name: 'Keep me' })).toBeInTheDocument();
});

test('marking an answer as correct rates exactly this answer', async () => {
  replies['/api/feedback'] = { status: 503, body: { detail: 'down' } };
  render(<App />);
  await ask('Rate me');
  await userEvent.click(await screen.findByRole('button', { name: 'Mark as correct' }));
  replies['/api/feedback'] = { body: { saved: true } };
  await userEvent.click(await screen.findByRole('button', { name: 'Not saved, try again' }));
  expect(await screen.findByText('Saved as an example')).toBeInTheDocument();
  expect(calls.at(-1)).toMatchObject({ path: '/api/feedback', body: { checkpoint_id: 'c1', mode: 'supervisor' } });
});

test('the start page is empty when it is opened from a chat', async () => {
  render(<App />);
  await ask('First');
  await screen.findByText('178 films');
  act(() => { location.hash = '#/'; });
  expect(await screen.findByRole('heading', { name: 'What do you want to know?' })).toBeInTheDocument();
});

test('a chat can be renamed and pinned, and both survive a reload', async () => {
  render(<App />);
  await ask('Old name');
  await screen.findByText('178 films');
  await userEvent.click(screen.getByRole('button', { name: 'Options for chat: Old name' }));
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Rename' }));
  const name = await screen.findByRole('textbox', { name: 'Chat name' });
  await userEvent.clear(name);
  await userEvent.type(name, 'New name{Enter}');
  await userEvent.click(await screen.findByRole('button', { name: 'Options for chat: New name' }));
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Pin' }));
  expect(await screen.findByRole('heading', { name: 'Pinned' })).toBeInTheDocument();
  expect(JSON.parse(localStorage.getItem('chats')!).state.chats[0]).toMatchObject({ title: 'New name', pinned: true });
});

test('a pinned chat is kept when old chats are dropped', async () => {
  useStore.setState({ chats: Array.from({ length: 40 }, (_, i) => ({ id: `c${i}`, title: `Chat ${i}`, updatedAt: 100 - i, turns: [], pinned: i === 39 })) });
  await useStore.getState().ask('new', 'Newest');
  await useStore.getState().ask('newer', 'Newer');
  expect(useStore.getState().chats.map((c) => c.id)).toContain('c39');
  expect(useStore.getState().chats.map((c) => c.id)).not.toContain('c38');
});

test('Ctrl+K finds a table and opens it', async () => {
  replies['/api/schema'] = { body: ['film', 'store'].map((table) => ({ table, description: null, columns: [{ name: `${table}_id`, type: 'integer', description: null }] })) };
  render(<App />);
  await userEvent.keyboard('{Control>}k{/Control}');
  await screen.findByRole('option', { name: 'store' });
  await userEvent.type(screen.getByRole('combobox', { name: 'Search' }), 'store{Enter}');
  expect(await screen.findByRole('heading', { name: 'store' })).toBeInTheDocument();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

test('a result cut by the row cap says so, also in the export menu', async () => {
  replies['/api/chat'] = { body: { ...base, truncated: true } };
  render(<App />);
  await ask('List all films');
  expect(await screen.findByText('First 2 rows')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Export' }));
  expect(await screen.findByText(/Only the first 2 rows/)).toBeInTheDocument();
});
