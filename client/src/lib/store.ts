import { create } from 'zustand';
import { createJSONStorage, persist } from 'zustand/middleware';
import { api, type ChatResponse, type Mode } from './api';
import { DESIGNS } from './designs';
import { newId, read, write } from './utils';

export type Turn = {
  id: string;
  question: string;
  mode: Mode;
  model: string;
  startedAt: number;
  seconds?: number;
  status: 'pending' | 'done' | 'interrupted' | 'error';
  response?: ChatResponse;
  error?: string;
  feedback?: 'saving' | 'saved' | 'error';
  hiddenRows?: number; // rows left out when the chat was saved to this browser
};
// A chat's id is its thread id: the backend keeps the conversation's memory under it.
export type Chat = { id: string; title: string; updatedAt: number; turns: Turn[]; pinned?: boolean };
export type Theme = 'system' | 'light' | 'dark';

const MAX_CHATS = 40;
const MAX_SAVED_ROWS = 200;

// No login in this playground: a random id per browser stands in for the user, so the agent's
// long-term memories belong to this browser.
const userId = (() => {
  const id = read('userId') ?? newId();
  write('userId', id);
  return id;
})();

type State = { chats: Chat[]; models: string[]; model: string; mode: Mode; reviewSql: boolean; theme: Theme; draft: string };
type Actions = {
  loadModels: () => Promise<void>;
  set: (settings: Partial<Pick<State, 'model' | 'mode' | 'reviewSql' | 'theme' | 'draft'>>) => void;
  ask: (chatId: string, question: string) => Promise<void>;
  answer: (chatId: string, turnId: string, value: unknown) => Promise<void>;
  retry: (chatId: string, turnId: string) => Promise<void>;
  rate: (chatId: string, turnId: string) => Promise<void>;
  renameChat: (chatId: string, title: string) => void;
  pinChat: (chatId: string, pinned: boolean) => void;
  removeChat: (chatId: string) => void;
  restoreChat: (chat: Chat) => void;
};

const storedMode = read('agentMode');

export const useStore = create<State & Actions>()(
  persist(
    (setState, get) => {
      const patch = (chatId: string, turnId: string, change: Partial<Turn>) =>
        setState((s) => ({
          chats: s.chats.map((c) =>
            c.id === chatId ? { ...c, turns: c.turns.map((t) => (t.id === turnId ? { ...t, ...change } : t)) } : c),
        }));

      const run = async (chatId: string, turn: Turn, call: () => Promise<ChatResponse>) => {
        const started = Date.now();
        const spent = turn.seconds ?? 0; // time already used before an approval
        const seconds = () => spent + (Date.now() - started) / 1000;
        try {
          const response = await call();
          patch(chatId, turn.id, { status: response.status, response, error: undefined, seconds: seconds() });
        } catch (e) {
          patch(chatId, turn.id, { status: 'error', error: (e as Error).message, seconds: seconds() });
        }
      };

      const send = (chatId: string, turn: Turn) =>
        run(chatId, turn, () =>
          api.chat({
            query: turn.question,
            thread_id: chatId,
            user_id: userId,
            mode: turn.mode,
            model: turn.model || undefined,
            review_sql: get().reviewSql,
          }));

      const find = (chatId: string, turnId: string) =>
        get().chats.find((c) => c.id === chatId)?.turns.find((t) => t.id === turnId);

      return {
        chats: [],
        models: [],
        model: read('selectedModel') ?? '',
        mode: storedMode && storedMode in DESIGNS ? (storedMode as Mode) : 'supervisor',
        reviewSql: read('reviewSql') === 'true',
        theme: (['light', 'dark'].includes(read('theme') ?? '') ? read('theme') : 'system') as Theme,
        draft: '',

        // The backend owns the list of models (backend/app/config.py).
        loadModels: async () => {
          const { models, default: fallback } = await api.models();
          const { model } = get();
          setState({ models });
          get().set({ model: models.includes(model) ? model : fallback });
        },

        set: (settings) => {
          if (settings.model !== undefined) write('selectedModel', settings.model);
          if (settings.mode) write('agentMode', settings.mode);
          if (settings.reviewSql !== undefined) write('reviewSql', String(settings.reviewSql));
          if (settings.theme) write('theme', settings.theme);
          setState(settings);
        },

        ask: async (chatId, question) => {
          const { mode, model } = get();
          const turn: Turn = { id: newId(), question, mode, model, startedAt: Date.now(), status: 'pending' };
          setState((s) => {
            const chat = s.chats.find((c) => c.id === chatId) ?? { id: chatId, title: question, updatedAt: 0, turns: [] };
            const updated = { ...chat, updatedAt: Date.now(), turns: [...chat.turns, turn] };
            const chats = [updated, ...s.chats.filter((c) => c.id !== chatId)];
            return { draft: '', chats: chats.filter((c, i) => i < MAX_CHATS || c.pinned) }; // pinned chats are never dropped
          });
          await send(chatId, turn);
        },

        answer: async (chatId, turnId, value) => {
          const turn = find(chatId, turnId);
          const interrupt = turn?.response?.interrupt;
          if (!turn || !interrupt || turn.status === 'pending') return;
          patch(chatId, turnId, { status: 'pending', startedAt: Date.now() });
          await run(chatId, turn, () =>
            api.resume({
              thread_id: chatId,
              interrupt_id: interrupt.id,
              value,
              user_id: userId,
              mode: turn.mode,
              model: turn.model || undefined,
              review_sql: get().reviewSql,
            }));
        },

        // Uses the settings of now: a common fix is to pick another model and try again.
        retry: async (chatId, turnId) => {
          const turn = find(chatId, turnId);
          if (!turn || turn.status === 'pending') return;
          const { mode, model } = get();
          const fresh: Partial<Turn> = { mode, model, status: 'pending', startedAt: Date.now(), seconds: undefined, response: undefined, error: undefined };
          patch(chatId, turnId, fresh);
          await send(chatId, { ...turn, ...fresh });
        },

        // Saves the question and its SQL as an example the agents can reuse.
        rate: async (chatId, turnId) => {
          const turn = find(chatId, turnId);
          if (!turn?.response) return;
          patch(chatId, turnId, { feedback: 'saving' });
          try {
            await api.feedback({
              thread_id: chatId,
              checkpoint_id: turn.response.checkpoint_id,
              user_id: userId,
              mode: turn.mode,
              model: turn.model || undefined,
            });
            patch(chatId, turnId, { feedback: 'saved' });
          } catch {
            patch(chatId, turnId, { feedback: 'error' });
          }
        },

        renameChat: (chatId, title) => setState((s) => ({ chats: s.chats.map((c) => (c.id === chatId ? { ...c, title } : c)) })),
        pinChat: (chatId, pinned) => setState((s) => ({ chats: s.chats.map((c) => (c.id === chatId ? { ...c, pinned } : c)) })),
        removeChat: (chatId) => setState((s) => ({ chats: s.chats.filter((c) => c.id !== chatId) })),
        restoreChat: (chat) =>
          setState((s) => ({ chats: [...s.chats, chat].sort((a, b) => b.updatedAt - a.updatedAt) })),
      };
    },
    {
      name: 'chats',
      version: 1,
      storage: createJSONStorage(() => ({ getItem: read, setItem: write, removeItem: (k) => localStorage.removeItem(k) })),
      // Results can be thousands of rows; localStorage holds about 5 MB.
      partialize: (s) => ({
        chats: s.chats.map((c) => ({
          ...c,
          turns: c.turns.map((t) => {
            const rows = t.response?.queryResult;
            if (!rows || rows.length <= MAX_SAVED_ROWS) return t;
            return {
              ...t,
              hiddenRows: rows.length - MAX_SAVED_ROWS,
              response: { ...t.response!, queryResult: rows.slice(0, MAX_SAVED_ROWS) },
            };
          }),
        })),
      }),
      // A request doesn't survive a reload, so its turn would wait forever.
      merge: (saved, current) => {
        const chats = ((saved as State | undefined)?.chats ?? []).map((c) => ({
          ...c,
          turns: c.turns.map((t): Turn => ({
            ...t,
            feedback: t.feedback === 'saving' ? undefined : t.feedback,
            ...(t.status === 'pending' && { status: 'error', error: 'The page was reloaded before the answer arrived.' }),
          })),
        }));
        return { ...current, chats };
      },
    },
  ),
);
