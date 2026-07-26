import React from 'react';
import ReactSelect from 'react-select';
import { cn } from '@/lib/utils';

export type PipelineJobOption = {
  value: string;
  label: string;
};

type PipelineJobIdSelectProps = {
  label: string;
  options?: PipelineJobOption[];
  value?: string | null;
  onChange: (value: string | null) => void;
  required?: boolean;
  helperText?: string;
  emptyText?: string;
  className?: string;
};

export default function PipelineJobIdSelect({
  label,
  options = [],
  value,
  onChange,
  required = true,
  helperText,
  emptyText = 'No completed upstream jobs found. Refresh outputs or run the prior step first.',
  className,
}: PipelineJobIdSelectProps) {
  const selected = options.find((opt) => opt.value === value) || null;
  const missingRequired = required && options.length > 0 && !value;

  return (
    <div className={cn('rounded-xl border border-slate-200 bg-white p-3', className)}>
      <label className="mb-1.5 block text-[11px] font-bold uppercase tracking-wide text-slate-500">
        {label}
        {required ? <span className="text-rose-500"> *</span> : null}
      </label>
      {options.length > 0 ? (
        <ReactSelect
          value={selected}
          onChange={(option) => onChange(option ? option.value : null)}
          options={options}
          isClearable
          placeholder="Select a job / pipeline ID…"
          className="text-xs"
          classNamePrefix="job-id-select"
          styles={{
            control: (base, state) => ({
              ...base,
              minHeight: '36px',
              borderColor: missingRequired ? '#fda4af' : state.isFocused ? '#93c5fd' : '#cbd5e1',
              boxShadow: state.isFocused ? '0 0 0 1px #93c5fd' : 'none',
              fontSize: '12px',
            }),
            menu: (base) => ({ ...base, zIndex: 70 }),
            option: (base, state) => ({
              ...base,
              fontSize: '12px',
              backgroundColor: state.isSelected ? '#dbeafe' : state.isFocused ? '#eff6ff' : 'white',
              color: state.isSelected ? '#1d4ed8' : '#0f172a',
            }),
          }}
        />
      ) : (
        <p className="rounded-md border border-dashed border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-500">
          {emptyText}
        </p>
      )}
      {helperText ? <p className="mt-1.5 text-[11px] text-slate-500">{helperText}</p> : null}
      {missingRequired ? (
        <p className="mt-1.5 text-[11px] font-medium text-rose-600">Select a job ID to continue.</p>
      ) : null}
    </div>
  );
}

export function canConfirmWithJobId(
  options: PipelineJobOption[] | undefined,
  value: string | null | undefined,
  required = true,
): boolean {
  if (!required) return true;
  const list = Array.isArray(options) ? options : [];
  if (list.length === 0) return true;
  return Boolean(value);
}
