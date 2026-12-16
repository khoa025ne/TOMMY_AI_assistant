import type { ReactNode } from 'react';

const paths: Record<string, ReactNode> = {
  home: <><path d="M4 5h16v12H9l-5 3V5Z" /><path d="M8 9h8m-8 4h5" /></>,
  lab: <><path d="M9 3h6m-5 0v6l-5 8a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-8V3M8 14h8" /><path d="M11 17h.01m3 .5h.01" /></>,
  plus: <path d="M12 5v14M5 12h14" />,
  clock: <><circle cx="12" cy="12" r="8" /><path d="M12 8v4l3 2" /></>,
  arrow: <path d="M6 12h12m-5-5 5 5-5 5" />,
  up: <path d="M12 19V5M6 11l6-6 6 6" />,
  guide: <><path d="m5 6 4-2 6 2 4-2v14l-4 2-6-2-4 2V6Zm4-2v14m6-12v14" /></>,
  assistant: <><path d="M5 6h14v11h-8l-4 3v-3H5V6Z" /><path d="M8 10h8m-8 3h4" /></>,
  chart: <><path d="M5 5v14h14M9 15v-2m4 2V9m4 6V6" /></>,
  list: <><path d="M8 7h11M8 12h11M8 17h11M5 7h.01M5 12h.01M5 17h.01" /></>,
  file: <><path d="M6 4h8l4 4v12H6V4Zm8 0v5h4M9 12h6m-6 4h6" /></>,
  handoff: <><path d="M7 6h12m-3-3 3 3-3 3M17 18H5m3-3-3 3 3 3" /><path d="M5 9v3m14 0v3" /></>,
  context: <><path d="M4 7V4h3m10 0h3v3m0 10v3h-3M7 20H4v-3M9 12h6m-3-3v6" /></>,
  sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M5 19l1.4-1.4M17.6 6.4 19 5" /></>,
  moon: <path d="M19.5 15A8 8 0 0 1 9 4.5 8 8 0 1 0 19.5 15Z" />,
  menu: <path d="M4 7h16M4 12h16M4 17h16" />,
  close: <path d="m6 6 12 12M6 18 18 6" />,
  chevron: <path d="m7 10 5 5 5-5" />,
  stop: <rect x="7" y="7" width="10" height="10" rx="1" />,
};

export function Icon({ name, size = 20 }: { name: keyof typeof paths; size?: number }) {
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round">{paths[name]}</svg>;
}

export function BrandMark() { return <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>; }
