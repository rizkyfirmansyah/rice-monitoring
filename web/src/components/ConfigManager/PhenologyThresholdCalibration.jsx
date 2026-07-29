import React, { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, RotateCcw, Save, Check } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { cn } from '@/lib/utils';

export const DEFAULT_PHENOLOGY_THRESHOLDS = {
  flooded_ndvi_last_max: 0.4,
  flooded_lswi_last_min: 0.1,
  flooded_vh_last_max: -15.0,
  vegetative_ndvi_last_min: 0.4,
  vegetative_ndvi_last_max: 0.72,
  vegetative_ndvi_amp_min: 0.12,
  vegetative_vh_amp_min: 0.9,
  generative_ndvi_max_min: 0.72,
  generative_ndvi_last_min: 0.62,
  generative_lswi_mean_min: 0.0,
  generative_vh_last_min: -13.5,
  harvest_ndvi_max_min: 0.65,
  harvest_ndvi_last_max: 0.55,
  harvest_ndvi_amp_min: 0.18,
  harvest_vvvh_last_min: 3.0,
  harvest_vvvh_amp_min: 0.8,
  harvest_vh_drop_min: 0.8,
  fallow_ndvi_last_max: 0.35,
  fallow_lswi_last_max: 0.05,
  fallow_vh_last_max: -14.5,
  fallow_vvvh_last_max: 2.2,
};

const PRESET_STORAGE_KEY = 'rice-monitoring.phenology-threshold-preset';

const STAGE_GROUPS = [
  {
    id: 'flooded',
    stage: 1,
    title: 'Flooded / Land Prep',
    subtitle: 'Pengolahan Lahan Tanam',
    hint: 'Optical: Low NDVI + High LSWI',
    radarHint: 'Radar: Low Backscatter (VH)',
    badgeClass: 'bg-blue-500/15 text-blue-700 border-blue-500/30',
    fields: [
      { key: 'flooded_ndvi_last_max', label: 'NDVI Last Max', min: 0.1, max: 0.5, step: 0.01 },
      { key: 'flooded_lswi_last_min', label: 'LSWI Last Min', min: 0.0, max: 0.3, step: 0.01 },
      { key: 'flooded_vh_last_max', label: 'VH Last Max (dB)', min: -25, max: -10, step: 0.1 },
    ],
  },
  {
    id: 'vegetative',
    stage: 2,
    title: 'Vegetative Growth',
    subtitle: 'Fase Vegetatif',
    hint: 'Optical: NDVI rises rapidly',
    radarHint: 'Radar: Increasing VH amplitude',
    badgeClass: 'bg-emerald-500/15 text-emerald-700 border-emerald-500/30',
    fields: [
      { key: 'vegetative_ndvi_last_min', label: 'NDVI Last Min', min: 0.2, max: 0.6, step: 0.01 },
      { key: 'vegetative_ndvi_last_max', label: 'NDVI Last Max', min: 0.5, max: 0.9, step: 0.01 },
      { key: 'vegetative_ndvi_amp_min', label: 'NDVI Amp Min', min: 0.05, max: 0.3, step: 0.01 },
      { key: 'vegetative_vh_amp_min', label: 'VH Amp Min (dB)', min: 0.3, max: 2.0, step: 0.05 },
    ],
  },
  {
    id: 'generative',
    stage: 3,
    title: 'Generative / Heading Phase',
    subtitle: null,
    hint: 'Optical: NDVI near peak',
    radarHint: 'Radar: Near-peak / max backscatter',
    badgeClass: 'bg-yellow-500/15 text-yellow-700 border-yellow-500/30',
    fields: [
      { key: 'generative_ndvi_max_min', label: 'NDVI Max Min', min: 0.5, max: 0.9, step: 0.01 },
      { key: 'generative_ndvi_last_min', label: 'NDVI Last Min', min: 0.4, max: 0.8, step: 0.01 },
      { key: 'generative_lswi_mean_min', label: 'LSWI Mean Min', min: -0.2, max: 0.3, step: 0.01 },
      { key: 'generative_vh_last_min', label: 'VH Last Min (dB)', min: -20, max: -8, step: 0.1 },
    ],
  },
  {
    id: 'harvest',
    stage: 4,
    title: 'Harvest / Ripening',
    subtitle: 'Pematangan',
    hint: 'Optical: NDVI decreases, LSWI stays elevated',
    radarHint: 'Radar: Backscatter drops as fields drain',
    badgeClass: 'bg-amber-500/15 text-amber-700 border-amber-500/30',
    fields: [
      { key: 'harvest_ndvi_max_min', label: 'NDVI Max Min', min: 0.4, max: 0.85, step: 0.01 },
      { key: 'harvest_ndvi_last_max', label: 'NDVI Last Max', min: 0.3, max: 0.7, step: 0.01 },
      { key: 'harvest_ndvi_amp_min', label: 'NDVI Amp Min', min: 0.05, max: 0.4, step: 0.01 },
      { key: 'harvest_vvvh_last_min', label: 'VV−VH Last Min', min: 1.0, max: 6.0, step: 0.1 },
      { key: 'harvest_vvvh_amp_min', label: 'VV−VH Amp Min', min: 0.2, max: 2.0, step: 0.05 },
      { key: 'harvest_vh_drop_min', label: 'VH Drop Min (dB)', min: 0.2, max: 2.0, step: 0.05 },
    ],
  },
  {
    id: 'fallow',
    stage: 5,
    title: 'Fallow / Bare Land',
    subtitle: 'Bera',
    hint: 'Optical: Low NDVI + Low LSWI',
    radarHint: 'Radar: Persistently low backscatter',
    badgeClass: 'bg-slate-500/15 text-slate-700 border-slate-500/30',
    fields: [
      { key: 'fallow_ndvi_last_max', label: 'NDVI Last Max', min: 0.1, max: 0.5, step: 0.01 },
      { key: 'fallow_lswi_last_max', label: 'LSWI Last Max', min: -0.1, max: 0.2, step: 0.01 },
      { key: 'fallow_vh_last_max', label: 'VH Last Max (dB)', min: -25, max: -8, step: 0.1 },
      { key: 'fallow_vvvh_last_max', label: 'VV−VH Last Max', min: 0.5, max: 4.0, step: 0.1 },
    ],
  },
];

function toNum(value, fallback) {
  const n = Number(value);
  return Number.isFinite(n) ? n : fallback;
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function formatRange(min, max) {
  const fmt = (n) => (Number.isInteger(n) ? String(n) : String(n));
  return `Range: ${fmt(min)} – ${fmt(max)}`;
}

function BoundedThresholdField({ field, value, onChange }) {
  const numeric = toNum(value, field.min);
  const clamped = clamp(numeric, field.min, field.max);
  const pct = ((clamped - field.min) / (field.max - field.min)) * 100;
  const decimals = String(field.step).includes('.') ? String(field.step).split('.')[1].length : 0;

  const commit = (raw) => {
    const parsed = Number(raw);
    if (!Number.isFinite(parsed)) {
      onChange(DEFAULT_PHENOLOGY_THRESHOLDS[field.key]);
      return;
    }
    onChange(Number(clamp(parsed, field.min, field.max).toFixed(decimals)));
  };

  const displayValue =
    value === '' || value === '-' || value === '.' || value === '-.'
      ? value
      : Number.isFinite(Number(value))
        ? value
        : '';

  return (
    <div className="space-y-1.5">
      <Label className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
        {field.label}
      </Label>
      <Input
        type="number"
        min={field.min}
        max={field.max}
        step={field.step}
        value={displayValue}
        onChange={(e) => {
          const raw = e.target.value;
          if (raw === '' || raw === '-' || raw === '.' || raw === '-.') {
            onChange(raw);
            return;
          }
          const parsed = Number(raw);
          if (!Number.isFinite(parsed)) return;
          if (parsed < field.min || parsed > field.max) {
            commit(raw);
            return;
          }
          onChange(raw);
        }}
        onBlur={(e) => commit(e.target.value)}
        className="h-9 font-mono text-sm tabular-nums"
      />
      <div className="px-0.5">
        <input
          type="range"
          min={field.min}
          max={field.max}
          step={field.step}
          value={clamped}
          onChange={(e) => commit(e.target.value)}
          className="h-1.5 w-full cursor-pointer appearance-none rounded-full bg-slate-200 accent-blue-600"
          style={{
            background: `linear-gradient(to right, #2563eb ${pct}%, #e2e8f0 ${pct}%)`,
          }}
          aria-label={field.label}
        />
      </div>
      <p className="text-[10px] text-slate-400">{formatRange(field.min, field.max)}</p>
    </div>
  );
}

export default function PhenologyThresholdCalibration({
  thresholds = {},
  onChange,
  onApply,
  className,
}) {
  const [expanded, setExpanded] = useState(() => new Set(['flooded']));
  const [status, setStatus] = useState(null);

  const merged = useMemo(
    () => ({ ...DEFAULT_PHENOLOGY_THRESHOLDS, ...(thresholds || {}) }),
    [thresholds],
  );

  const setField = (key, value) => {
    onChange?.({ ...merged, [key]: value });
  };

  const toggleStage = (id) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const resetStage = (group) => {
    const next = { ...merged };
    for (const field of group.fields) {
      next[field.key] = DEFAULT_PHENOLOGY_THRESHOLDS[field.key];
    }
    onChange?.(next);
    setStatus({ type: 'success', text: `Stage ${group.stage} reset to defaults.` });
  };

  const clampAll = () => {
    const next = { ...merged };
    for (const group of STAGE_GROUPS) {
      for (const field of group.fields) {
        const decimals = String(field.step).includes('.')
          ? String(field.step).split('.')[1].length
          : 0;
        const n = toNum(next[field.key], DEFAULT_PHENOLOGY_THRESHOLDS[field.key]);
        next[field.key] = Number(clamp(n, field.min, field.max).toFixed(decimals));
      }
    }
    return next;
  };

  const handleApply = () => {
    const next = clampAll();
    onChange?.(next);
    onApply?.(next);
    setStatus({ type: 'success', text: 'Thresholds applied for Step 4 phenology classification.' });
  };

  const handleSavePreset = () => {
    const next = clampAll();
    onChange?.(next);
    try {
      localStorage.setItem(
        PRESET_STORAGE_KEY,
        JSON.stringify({ savedAt: new Date().toISOString(), thresholds: next }),
      );
      setStatus({ type: 'success', text: 'Threshold preset saved in this browser.' });
    } catch {
      setStatus({ type: 'error', text: 'Could not save preset (storage unavailable).' });
    }
  };

  return (
    <div className={cn('space-y-4', className)}>
      <div className="space-y-2.5">
        {STAGE_GROUPS.map((group) => {
          const isOpen = expanded.has(group.id);
          return (
            <div
              key={group.id}
              className={cn(
                'overflow-hidden rounded-lg border transition-colors',
                isOpen ? 'border-slate-300 bg-white shadow-sm' : 'border-slate-200 bg-slate-50/80',
              )}
            >
              <div className="flex items-center gap-3 px-3 py-2.5">
                <button
                  type="button"
                  onClick={() => toggleStage(group.id)}
                  className="flex min-w-0 flex-1 items-center gap-3 text-left"
                  aria-expanded={isOpen}
                >
                  <span
                    className={cn(
                      'flex h-8 w-8 shrink-0 items-center justify-center rounded-full border text-xs font-bold',
                      group.badgeClass,
                    )}
                  >
                    {group.stage}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-baseline gap-x-2">
                      <span className="text-sm font-semibold text-slate-900">
                        Stage {group.stage}: {group.title}
                      </span>
                      {group.subtitle ? (
                        <span className="text-xs text-slate-400">({group.subtitle})</span>
                      ) : null}
                    </span>
                    <span className="mt-0.5 block text-xs text-slate-500">
                      {group.hint}
                      <span className="mx-1.5 text-slate-300">|</span>
                      {group.radarHint}
                    </span>
                  </span>
                  {isOpen ? (
                    <ChevronDown className="h-4 w-4 shrink-0 text-slate-400" />
                  ) : (
                    <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" />
                  )}
                </button>
                {isOpen ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-8 shrink-0 border-slate-200 text-xs"
                    onClick={() => resetStage(group)}
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    Reset Stage
                  </Button>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-8 shrink-0 border-slate-200 text-xs text-slate-500"
                    onClick={() => toggleStage(group.id)}
                  >
                    Expand
                  </Button>
                )}
              </div>

              {isOpen ? (
                <div className="border-t border-slate-100 bg-white px-3 pb-3 pt-3">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {group.fields.map((field) => (
                      <BoundedThresholdField
                        key={field.key}
                        field={field}
                        value={merged[field.key]}
                        onChange={(v) => setField(field.key, v)}
                      />
                    ))}
                  </div>
                </div>
              ) : null}
            </div>
          );
        })}
      </div>

      {status ? (
        <div
          className={cn(
            'rounded-md border px-3 py-2 text-xs',
            status.type === 'error'
              ? 'border-rose-200 bg-rose-50 text-rose-800'
              : 'border-emerald-200 bg-emerald-50 text-emerald-800',
          )}
        >
          {status.text}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
        <Button type="button" variant="outline" size="sm" onClick={handleSavePreset}>
          <Save className="h-3.5 w-3.5" />
          Save Threshold Preset
        </Button>
        <Button type="button" size="sm" onClick={handleApply}>
          <Check className="h-3.5 w-3.5" />
          Apply Changes
        </Button>
      </div>
    </div>
  );
}
