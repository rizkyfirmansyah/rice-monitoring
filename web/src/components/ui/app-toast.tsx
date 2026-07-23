import React, { useEffect } from 'react';
import { X } from 'lucide-react';
import { cn } from '@/lib/utils';

type AppToastProps = {
  open: boolean;
  type?: 'success' | 'error' | 'info' | 'warning' | string;
  title?: string;
  message?: string;
  onClose: () => void;
  delayMs?: number;
  autohide?: boolean;
};

const toneClass: Record<string, string> = {
  success: 'border-emerald-200 bg-emerald-50 text-emerald-900',
  error: 'border-rose-200 bg-rose-50 text-rose-900',
  danger: 'border-rose-200 bg-rose-50 text-rose-900',
  warning: 'border-amber-200 bg-amber-50 text-amber-900',
  info: 'border-blue-200 bg-blue-50 text-blue-900',
  secondary: 'border-slate-200 bg-white text-slate-900',
};

export function AppToast({
  open,
  type = 'info',
  title,
  message,
  onClose,
  delayMs = 3000,
  autohide = true,
}: AppToastProps) {
  useEffect(() => {
    if (!open || !autohide || !message) return undefined;
    const timer = window.setTimeout(onClose, delayMs);
    return () => window.clearTimeout(timer);
  }, [open, autohide, delayMs, message, onClose]);

  if (!open || !message) return null;

  const resolvedTitle =
    title ||
    (type === 'success'
      ? 'Success'
      : type === 'error' || type === 'danger'
        ? 'Error'
        : type === 'warning'
          ? 'Warning'
          : type === 'info'
            ? 'Info'
            : 'Message');

  return (
    <div className="pointer-events-none fixed right-3 top-3 z-[2000] w-[min(100vw-1.5rem,22rem)]">
      <div
        className={cn(
          'pointer-events-auto rounded-lg border p-3 shadow-lg',
          toneClass[type] || toneClass.secondary,
        )}
        role="status"
      >
        <div className="mb-1 flex items-start justify-between gap-2">
          <strong className="text-sm">{resolvedTitle}</strong>
          <button
            type="button"
            className="rounded p-0.5 opacity-70 hover:opacity-100"
            onClick={onClose}
            aria-label="Dismiss"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <p className="text-sm leading-snug">{message}</p>
      </div>
    </div>
  );
}
