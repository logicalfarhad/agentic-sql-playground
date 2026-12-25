import { Menu, Plus } from 'lucide-react';
import { Dialog, Tooltip } from 'radix-ui';
import { useEffect, useState } from 'react';
import { HashRouter, Navigate, Outlet, Route, Routes, useNavigate } from 'react-router';
import { toast, Toaster } from 'sonner';
import { Sidebar } from './components/sidebar';
import { Button } from './components/ui/controls';
import { useStore } from './lib/store';
import { newId } from './lib/utils';
import { AboutPage } from './pages/about';
import { ChatPage } from './pages/chat';
import { DataPage } from './pages/data';

function useTheme() {
  const theme = useStore((s) => s.theme);
  useEffect(() => {
    const system = matchMedia('(prefers-color-scheme: dark)');
    const apply = () => {
      const dark = theme === 'dark' || (theme === 'system' && system.matches);
      document.documentElement.dataset.theme = dark ? 'dark' : 'light';
      document.querySelector('meta[name="theme-color"]')?.setAttribute('content', dark ? '#0e1415' : '#f5f7f7');
    };
    apply();
    system.addEventListener('change', apply);
    return () => system.removeEventListener('change', apply);
  }, [theme]);
}

function Shell() {
  const [open, setOpen] = useState(false);
  const navigate = useNavigate();
  useTheme();
  useEffect(() => {
    useStore.getState().loadModels().catch((e: Error) => toast.error('Could not load the models', { description: e.message }));
  }, []);

  return (
    <div className="flex h-dvh">
      <aside className="hidden w-68 shrink-0 border-r border-line md:block"><Sidebar /></aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-line px-2 py-1 md:hidden">
          <Dialog.Root open={open} onOpenChange={setOpen}>
            <Dialog.Trigger asChild><Button variant="ghost" size="icon" aria-label="Open menu" className="size-11"><Menu /></Button></Dialog.Trigger>
            <Dialog.Portal>
              <Dialog.Overlay className="fixed inset-0 z-40 animate-fade bg-black/50" />
              <Dialog.Content aria-describedby={undefined} className="fixed inset-y-0 left-0 z-50 w-76 max-w-[85vw] animate-slide shadow-xl outline-none">
                <Dialog.Title className="sr-only">Menu</Dialog.Title>
                <Sidebar onNavigate={() => setOpen(false)} />
              </Dialog.Content>
            </Dialog.Portal>
          </Dialog.Root>
          <span className="text-[15px] font-semibold tracking-tight">LLM Insight Expert</span>
          <Button variant="ghost" size="icon" aria-label="New chat" className="size-11" onClick={() => navigate(`/chat/${newId()}`)}><Plus /></Button>
        </header>
        <main className="min-h-0 flex-1"><Outlet /></main>
      </div>
      <Toaster position="top-center" toastOptions={{ style: { background: 'var(--panel)', color: 'var(--ink)', borderColor: 'var(--line)', fontFamily: 'var(--font-sans)' } }} />
    </div>
  );
}

export function App() {
  return (
    <Tooltip.Provider delayDuration={400}>
      <HashRouter>
        <Routes>
          <Route element={<Shell />}>
            <Route index element={<ChatPage />} />
            <Route path="chat/:chatId" element={<ChatPage />} />
            <Route path="data" element={<DataPage />} />
            <Route path="about" element={<AboutPage />} />
            {/* Addresses of the old client, and anything unknown. */}
            <Route path="introduction" element={<Navigate to="/about" replace />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </HashRouter>
    </Tooltip.Provider>
  );
}
