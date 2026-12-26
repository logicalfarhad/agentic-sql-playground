# Client

The chat UI: React 19, TypeScript, Vite, Tailwind CSS 4, shadcn/ui (on Radix UI), Zustand, Recharts.

```bash
npm ci
npm run dev      # http://localhost:5173, sends /api to the backend on localhost:4000
npm test
npm run build    # type-checks, then writes build/
```

| Path | What it does |
|---|---|
| `src/index.css` | Design tokens for the light and dark theme, named as shadcn/ui expects. Components use tokens only, never a literal colour |
| `src/lib/api.ts` | The backend contract (types, requests, readable error messages) |
| `src/lib/store.ts` | Chats and settings. A chat's id is its backend thread id; chats are saved in this browser |
| `src/lib/export.ts` | CSV, copied tables and chart images |
| `src/components/command-menu.tsx` | Ctrl+K search over chats, tables and settings |
| `src/components/ui/` | shadcn/ui components, copied into the project (settings in `components.json`) |
| `src/components/` | Question box, answer, result panel (chart, table, SQL), approval card, agent steps |
| `src/pages/` | Chat, data (the schema), how it works |

Add a component with `npx shadcn@latest add dialog`. It picks up the app's colours and both themes by
itself. `ui/sonner.tsx` is changed by hand (it uses this app's theme setting and button colours), so
don't overwrite it. In charts, give `ChartContainer` colours as tokens (`var(--chart-1)`): its own light/dark option
expects a `.dark` class, which this app doesn't use.

Fonts: Instrument Sans (text) and JetBrains Mono (SQL and column names), served with the app from
`@fontsource-variable`.

Chart colours are checked for colour-blind readers in both themes. If you change `--chart-*`, check them again.
