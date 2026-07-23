import React from 'react';
import { cn } from '@/lib/utils';

type CheckboxFieldProps = {
  id?: string;
  checked?: boolean;
  disabled?: boolean;
  label?: React.ReactNode;
  title?: string;
  className?: string;
  labelClassName?: string;
  onChange?: (checked: boolean, event: React.ChangeEvent<HTMLInputElement>) => void;
};

/** Lightweight Tailwind checkbox field */
export function CheckboxField({
  id,
  checked,
  disabled,
  label,
  title,
  className,
  labelClassName,
  onChange,
}: CheckboxFieldProps) {
  return (
    <label
      title={title}
      className={cn('mb-0 flex cursor-pointer items-start gap-2 text-sm text-slate-700', className)}
    >
      <input
        id={id}
        type="checkbox"
        className="mt-0.5 h-4 w-4 shrink-0 rounded border-slate-300 text-blue-600 accent-blue-600 focus:ring-blue-500 disabled:cursor-not-allowed disabled:opacity-50"
        checked={!!checked}
        disabled={disabled}
        onChange={(e) => onChange?.(e.target.checked, e)}
      />
      {label != null ? <span className={cn('leading-snug', labelClassName)}>{label}</span> : null}
    </label>
  );
}

type SwitchFieldProps = CheckboxFieldProps;

/** Lightweight Tailwind switch field */
export function SwitchField({
  id,
  checked,
  disabled,
  label,
  title,
  className,
  labelClassName,
  onChange,
}: SwitchFieldProps) {
  return (
    <label
      title={title}
      className={cn('mb-0 flex cursor-pointer items-center gap-2 text-sm text-slate-700', className)}
    >
      <input
        id={id}
        type="checkbox"
        role="switch"
        className="h-4 w-8 shrink-0 cursor-pointer appearance-none rounded-full bg-slate-300 transition checked:bg-blue-600 disabled:cursor-not-allowed disabled:opacity-50 relative before:absolute before:left-0.5 before:top-0.5 before:h-3 before:w-3 before:rounded-full before:bg-white before:transition-transform checked:before:translate-x-4"
        checked={!!checked}
        disabled={disabled}
        onChange={(e) => onChange?.(e.target.checked, e)}
      />
      {label != null ? <span className={cn('leading-snug', labelClassName)}>{label}</span> : null}
    </label>
  );
}
