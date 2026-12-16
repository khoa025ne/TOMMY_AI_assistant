/// <reference types="vite/client" />
import { useState } from 'react';
import { createRoot } from "react-dom/client";
import { DeveloperLab } from './features/lab/DeveloperLab.js';
import { Playground, StudioSidebar } from './features/playground/Playground.js';
import { localApi } from './features/playground/transport.js';
import { Icon } from './icons.js';
import './style.css';

const origin = window.location.origin;
const canPreview = origin === 'http://127.0.0.1:5178';
const canPreviewLab = canPreview && import.meta.env.DEV;
const labHref = canPreviewLab ? '/lab?preview=1' : undefined;
const api = localApi(import.meta.env.VITE_TOMMY_LOCAL_API === '1', origin);
const labRoute = /^\/lab\/?$/.test(window.location.pathname);

function themePreference() {
  try {
    const stored = localStorage.getItem('tommy.studio.theme');
    if (stored === 'light' || stored === 'dark') return stored;
  } catch { /* Storage is optional. */ }
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

const initialTheme = themePreference();
document.documentElement.dataset.theme = initialTheme;

function App() {
  const [theme, setTheme] = useState(initialTheme);
  const dark = theme === 'dark';
  function toggleTheme() {
    const next = dark ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('tommy.studio.theme', next); } catch { /* Theme still changes in memory. */ }
    setTheme(next);
  }

  if (labRoute) {
    const enabled = new URLSearchParams(window.location.search).get('preview') === '1';
    const access = { kind: 'local-preview' as const, enabled, isDevelopment: canPreviewLab, hostname: window.location.hostname };
    return <div className="studio-shell lab-shell">
      <aside className="studio-sidebar"><StudioSidebar labHref={labHref} lab /></aside>
      <div className="lab-workspace">
        <header className="studio-header"><a className="button secondary" href="/">Playground</a>
          <button className="button icon-button theme-control" type="button" onClick={toggleTheme} aria-label={dark ? 'Bật giao diện sáng' : 'Bật giao diện tối'}><Icon name={dark ? 'sun' : 'moon'} /></button></header>
        <DeveloperLab access={access} />
      </div>
    </div>;
  }
  return <Playground api={api} canPreview={canPreview} labHref={labHref} dark={dark} toggleTheme={toggleTheme} />;
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing Studio mount element");

createRoot(root).render(<App />);
