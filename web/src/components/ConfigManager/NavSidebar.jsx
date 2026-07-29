import React from 'react';
import { cn } from '@/lib/utils';

export default function NavSidebar({
  categorized,
  activeGroup,
  showMobileNav,
  setShowMobileNav,
  scrollToGroup,
  /** When true, only list .env categories (admin System & API Config). */
  envOnly = false,
}) {
  return (
    <nav className="config-nav sticky top-20 self-start rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="nav-header flex items-center justify-between border-b border-slate-100 px-4 py-3">
        <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500">
          {envOnly ? 'Env Groups' : 'Quick Navigation'}
        </h3>
        <button
          type="button"
          className="nav-toggle rounded-md border border-slate-200 px-2 py-1 text-slate-600 lg:hidden"
          onClick={() => setShowMobileNav(!showMobileNav)}
          aria-label="Toggle navigation"
        >
          <span className={showMobileNav ? 'open' : ''}>☰</span>
        </button>
      </div>
      <ul className={cn('nav-list space-y-1 p-2', showMobileNav ? 'mobile-open' : '')}>
        {envOnly ? (
          <li>
            <button
              type="button"
              className={cn(
                'nav-item flex w-full items-center justify-between rounded-md px-3 py-2 text-left text-xs font-medium transition-colors',
                activeGroup === 'Storage & Cleanup'
                  ? 'bg-amber-600 text-white'
                  : 'text-slate-700 hover:bg-slate-50',
              )}
              onClick={() => scrollToGroup('Storage & Cleanup')}
            >
              <span className="nav-item-name truncate">Storage &amp; Cleanup</span>
              <span
                className={cn(
                  'nav-item-count rounded-full px-2 py-0.5 text-[10px]',
                  activeGroup === 'Storage & Cleanup' ? 'bg-white/25' : 'bg-slate-100 text-slate-500',
                )}
              >
                Policy
              </span>
            </button>
          </li>
        ) : null}
        {!envOnly ? (
          <>
            <li>
              <button
                type="button"
                className={cn(
                  'nav-item flex w-full items-center justify-between rounded-md px-3 py-2 text-left text-xs font-medium transition-colors',
                  activeGroup === 'Master Pipeline'
                    ? 'bg-blue-600 text-white'
                    : 'text-slate-700 hover:bg-slate-50',
                )}
                onClick={() => scrollToGroup('Master Pipeline')}
              >
                <span className="nav-item-name">Scheduled Pipeline</span>
                <span className="nav-item-count rounded-full bg-black/10 px-2 py-0.5 text-[10px]">
                  Auto
                </span>
              </button>
            </li>
            <li>
              <button
                type="button"
                className={cn(
                  'nav-item flex w-full items-center justify-between rounded-md px-3 py-2 text-left text-xs font-medium transition-colors',
                  activeGroup === 'Training Samples'
                    ? 'bg-blue-600 text-white'
                    : 'text-slate-700 hover:bg-slate-50',
                )}
                onClick={() => scrollToGroup('Training Samples')}
              >
                <span className="nav-item-name">Training Samples</span>
                <span className="nav-item-count rounded-full bg-black/10 px-2 py-0.5 text-[10px]">
                  Map
                </span>
              </button>
            </li>
          </>
        ) : null}
        {Object.keys(categorized).map((category) => {
          const keys = categorized[category];
          if (keys.length === 0) return null;
          const count = keys.length;
          const active = activeGroup === category;
          return (
            <li key={category}>
              <button
                type="button"
                className={cn(
                  'nav-item flex w-full items-center justify-between rounded-md px-3 py-2 text-left text-xs font-medium transition-colors',
                  active
                    ? envOnly
                      ? 'bg-amber-600 text-white'
                      : 'bg-blue-600 text-white'
                    : 'text-slate-700 hover:bg-slate-50',
                )}
                onClick={() => scrollToGroup(category)}
              >
                <span className="nav-item-name truncate">{category}</span>
                <span
                  className={cn(
                    'nav-item-count rounded-full px-2 py-0.5 text-[10px]',
                    active ? 'bg-white/25' : 'bg-slate-100 text-slate-500',
                  )}
                >
                  {count}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
