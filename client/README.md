# Client

The chat UI: React 19, TypeScript, Vite, Tailwind CSS 4, Radix UI, Zustand, Recharts.

```bash
npm ci
npm run dev      # http://localhost:5173, sends /api to the backend on localhost:4000
npm test
npm run build    # type-checks, then writes build/
```

| Path | What it does |
|---|---|
| `src/index.css` | Design tokens for the light and dark theme. Components use tokens only, never a literal colour |
| `src/lib/api.ts` | The backend contract (types, requests, readable error messages) |
| `src/lib/store.ts` | Chats and settings. A chat's id is its backend thread id; chats are saved in this browser |
| `src/components/ui/` | Shared controls: Radix behaviour with this app's look |
| `src/components/` | Question box, answer, result panel (chart, table, SQL), approval card, agent steps |
| `src/pages/` | Chat, data (the schema), how it works |

Chart colours are checked for colour-blind readers in both themes. If you change `--chart-*`, check them again.
