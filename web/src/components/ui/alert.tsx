import React from 'react';
import { cn } from '@/lib/utils';

type AlertProps = {
  variant?: 'info' | 'warning' | 'danger' | 'success' | string;
  className?: string;
  children: React.ReactNode;
  role?: string;
};

const variants: Record<string, string> = {
  info: 'border-blue-200 bg-blue-50 text-blue-900',
  warning: 'border-amber-200 bg-amber-50 text-amber-900',
  danger: 'border-rose-200 bg-rose-50 text-rose-900',
  success: 'border-emerald-200 bg-emerald-50 text-emerald-900',
};

export function Alert({ variant = 'info', className, children, role = 'alert' }: AlertProps) {
  return (
    <div
      role={role}
      className={cn(
        'rounded-md border px-3 py-2 text-sm',
        variants[variant] || variants.info,
        className,
      )}
    >
      {children}
    </div>
  );
}
