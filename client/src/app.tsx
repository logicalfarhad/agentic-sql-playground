import { Menu, Plus } from 'lucide-react';
import { useEffect, useState } from 'react';
import { HashRouter, Navigate, Outlet, Route, Routes, useNavigate } from 'react-router';
import { toast } from 'sonner';
import { CommandMenu } from './components/command-menu';
import { Sidebar } from './components/sidebar';
import { TopBar } from './components/top-bar';
import { Button } from './components/ui/button';
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from './components/ui/sheet';
import { Toaster } from './components/ui/sonner';
import { TooltipProvider } from './components/ui/tooltip';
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
      document.querySelector('meta[name="theme-color"]')?.setAttribute('content', dark ? '#10131a' : '#ffffff');
    };
    apply();
    system.addEventListener('change', apply);
    return () => system.removeEventListener('change', apply);
  }, [theme]);
}

function Shell() {
  const [open, setOpen] = useState(false);
  const [searching, setSearching] = useState(false);
  const navigate = useNavigate();
  useTheme();
  useEffect(() => {
    useStore.getState().loadModels().catch((e: Error) => toast.error('Could not load the models', { description: e.message }));
  }, []);

  return (
    <div className="flex h-dvh">
      <aside className="hidden w-64 shrink-0 border-r border-border md:block"><Sidebar onSearch={() => setSearching(true)} /></aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-border px-2 py-1 md:hidden">
          <Sheet open={open} onOpenChange={setOpen}>
            <SheetTrigger asChild><Button variant="ghost" size="icon" aria-label="Open menu" className="size-11"><Menu /></Button></SheetTrigger>
            <SheetContent side="left" showCloseButton={false} aria-describedby={undefined} className="gap-0">
              <SheetTitle className="sr-only">Menu</SheetTitle>
              <Sidebar onNavigate={() => setOpen(false)} onSearch={() => setSearching(true)} />
            </SheetContent>
          </Sheet>
          <span className="text-[15px] font-semibold tracking-tight">LLM Insight Expert</span>
          <Button variant="ghost" size="icon" aria-label="New chat" className="size-11" onClick={() => navigate(`/chat/${newId()}`)}><Plus /></Button>
        </header>
        <TopBar />
        <main className="min-h-0 flex-1"><Outlet /></main>
      </div>
      <CommandMenu open={searching} onOpenChange={setSearching} />
      <Toaster position="top-center" />
    </div>
  );
}

export function App() {
  return (
    <TooltipProvider delayDuration={400}>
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
    </TooltipProvider>
  );
}
