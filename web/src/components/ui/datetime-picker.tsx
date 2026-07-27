import * as React from 'react';
import { format } from 'date-fns';
import { Calendar as CalendarIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Calendar } from '@/components/ui/calendar';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { cn } from '@/lib/utils';

type DateTimePickerProps = {
  value?: Date | null;
  onChange?: (value: Date | null) => void;
  disabled?: boolean;
  placeholder?: string;
  className?: string;
  /** Display format for the trigger button */
  displayFormat?: string;
};

function pad2(n: number) {
  return String(n).padStart(2, '0');
}

function buildDateWithTime(base: Date, hour: number, minute: number) {
  const next = new Date(base);
  next.setHours(hour, minute, 0, 0);
  return next;
}

function TimeColumn({
  values,
  selected,
  onSelect,
  label,
}: {
  values: number[];
  selected: number;
  onSelect: (value: number) => void;
  label: string;
}) {
  const selectedRef = React.useRef<HTMLButtonElement | null>(null);

  React.useEffect(() => {
    selectedRef.current?.scrollIntoView({ block: 'center' });
  }, [selected]);

  return (
    <div className="flex w-14 flex-col">
      <div className="mb-1 text-center text-[10px] font-bold uppercase tracking-wide text-slate-400">
        {label}
      </div>
      <div className="h-48 overflow-y-auto rounded-md border border-slate-200 bg-slate-50/80 px-1 py-1">
        {values.map((value) => {
          const active = value === selected;
          return (
            <button
              key={value}
              type="button"
              ref={active ? selectedRef : undefined}
              onClick={() => onSelect(value)}
              className={cn(
                'mb-0.5 flex h-8 w-full items-center justify-center rounded-md font-mono text-xs transition',
                active
                  ? 'bg-blue-600 font-semibold text-white'
                  : 'text-slate-700 hover:bg-blue-50 hover:text-blue-700',
              )}
            >
              {pad2(value)}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/**
 * shadcn-style date + time picker (Popover + Calendar + hour/minute columns).
 */
export function DateTimePicker({
  value = null,
  onChange,
  disabled = false,
  placeholder = 'Select date & time',
  className,
  displayFormat = 'dd/MM/yyyy, HH:mm',
}: DateTimePickerProps) {
  const [open, setOpen] = React.useState(false);
  const selected = value instanceof Date && !Number.isNaN(value.getTime()) ? value : null;
  const hour = selected?.getHours() ?? 0;
  const minute = selected?.getMinutes() ?? 0;

  const hours = React.useMemo(() => Array.from({ length: 24 }, (_, i) => i), []);
  const minutes = React.useMemo(() => Array.from({ length: 60 }, (_, i) => i), []);

  const setTime = (nextHour: number, nextMinute: number) => {
    const base = selected || new Date();
    onChange?.(buildDateWithTime(base, nextHour, nextMinute));
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="outline"
          disabled={disabled}
          className={cn(
            'h-9 w-full justify-between border-slate-300 bg-white px-3 text-left text-xs font-normal hover:bg-white',
            !selected && 'text-slate-400',
            className,
          )}
        >
          <span>{selected ? format(selected, displayFormat) : placeholder}</span>
          <CalendarIcon className="h-4 w-4 text-slate-400" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className="w-auto border-slate-200 bg-white p-0 shadow-lg"
        sideOffset={6}
      >
        <div className="flex flex-col gap-3 p-3 sm:flex-row">
          <Calendar
            mode="single"
            selected={selected ?? undefined}
            onSelect={(day) => {
              if (!day) {
                onChange?.(null);
                return;
              }
              onChange?.(buildDateWithTime(day, hour, minute));
            }}
            initialFocus
          />
          <div className="flex gap-2 border-t border-slate-100 pt-3 sm:border-l sm:border-t-0 sm:pl-3 sm:pt-0">
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-center gap-1.5">
                <span className="rounded-md bg-blue-600 px-2 py-1 font-mono text-xs font-semibold text-white">
                  {pad2(hour)}
                </span>
                <span className="text-slate-400">:</span>
                <span className="rounded-md bg-blue-600 px-2 py-1 font-mono text-xs font-semibold text-white">
                  {pad2(minute)}
                </span>
              </div>
              <div className="flex gap-2">
                <TimeColumn
                  label="Hour"
                  values={hours}
                  selected={hour}
                  onSelect={(h) => setTime(h, minute)}
                />
                <TimeColumn
                  label="Min"
                  values={minutes}
                  selected={minute}
                  onSelect={(m) => setTime(hour, m)}
                />
              </div>
            </div>
          </div>
        </div>
        <div className="flex items-center justify-between border-t border-slate-100 px-3 py-2">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-8 text-xs text-blue-600 hover:bg-blue-50 hover:text-blue-700"
            onClick={() => onChange?.(null)}
          >
            Clear
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-8 text-xs text-blue-600 hover:bg-blue-50 hover:text-blue-700"
            onClick={() => {
              const now = new Date();
              onChange?.(now);
            }}
          >
            Today
          </Button>
          <Button
            type="button"
            size="sm"
            className="h-8 bg-blue-600 text-xs text-white hover:bg-blue-700"
            onClick={() => setOpen(false)}
          >
            Done
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  );
}

type TimePickerProps = {
  /** HH:mm (24h) */
  value?: string;
  onChange?: (value: string) => void;
  onBlur?: () => void;
  disabled?: boolean;
  className?: string;
  placeholder?: string;
};

/**
 * shadcn-style time-only picker for schedule HH:mm values.
 */
export function TimePicker({
  value = '',
  onChange,
  onBlur,
  disabled = false,
  className,
  placeholder = 'HH:mm',
}: TimePickerProps) {
  const [open, setOpen] = React.useState(false);
  const match = /^(\d{1,2}):(\d{2})$/.exec(String(value || '').trim());
  const hour = match ? Math.min(23, Math.max(0, Number(match[1]))) : 1;
  const minute = match ? Math.min(59, Math.max(0, Number(match[2]))) : 0;
  const display = match ? `${pad2(hour)}:${pad2(minute)}` : '';

  const hours = React.useMemo(() => Array.from({ length: 24 }, (_, i) => i), []);
  const minutes = React.useMemo(() => Array.from({ length: 60 }, (_, i) => i), []);

  const commit = (h: number, m: number) => {
    onChange?.(`${pad2(h)}:${pad2(m)}`);
  };

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) onBlur?.();
      }}
    >
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="outline"
          disabled={disabled}
          className={cn(
            'h-9 min-w-[140px] justify-between border-slate-300 bg-white px-3 text-left text-xs font-normal hover:bg-white',
            !display && 'text-slate-400',
            className,
          )}
        >
          <span className="font-mono">{display || placeholder}</span>
          <CalendarIcon className="h-4 w-4 text-slate-400" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-auto border-slate-200 bg-white p-3 shadow-lg">
        <div className="mb-2 flex items-center justify-center gap-1.5">
          <span className="rounded-md bg-blue-600 px-2 py-1 font-mono text-xs font-semibold text-white">
            {pad2(hour)}
          </span>
          <span className="text-slate-400">:</span>
          <span className="rounded-md bg-blue-600 px-2 py-1 font-mono text-xs font-semibold text-white">
            {pad2(minute)}
          </span>
        </div>
        <div className="flex gap-2">
          <TimeColumn label="Hour" values={hours} selected={hour} onSelect={(h) => commit(h, minute)} />
          <TimeColumn label="Min" values={minutes} selected={minute} onSelect={(m) => commit(hour, m)} />
        </div>
        <div className="mt-3 flex items-center justify-between border-t border-slate-100 pt-2">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-8 text-xs text-blue-600 hover:bg-blue-50"
            onClick={() => {
              const now = new Date();
              commit(now.getHours(), now.getMinutes());
            }}
          >
            Now
          </Button>
          <Button
            type="button"
            size="sm"
            className="h-8 bg-blue-600 text-xs text-white hover:bg-blue-700"
            onClick={() => {
              setOpen(false);
              onBlur?.();
            }}
          >
            Done
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  );
}
