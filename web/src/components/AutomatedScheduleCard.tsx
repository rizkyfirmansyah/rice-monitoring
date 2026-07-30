import React, { useMemo } from 'react';
import ReactSelect from 'react-select';
import { AlertTriangle, Clock, Play } from 'lucide-react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { CheckboxField, SwitchField } from '@/components/ui/checkbox-field';
import {
  clampFrequencyDays,
  MIN_FREQUENCY_DAYS,
  monthOptions,
  monthsSelectOptions,
  allMonthsValue,
  formatScheduleBannerWhen,
} from '@/components/ConfigManager/utils';
import { cn } from '@/lib/utils';

type District = { name?: string; label?: string } | string;

type AoiOption = {
  value: string;
  label: string;
  isDisabled?: boolean;
};

type MonthOption = {
  value: number | string;
  label: string;
};

type AutomatedScheduleCardProps = {
  districts?: District[];
  districtsLoading?: boolean;
  pipelineRequest: {
    aoi?: string[];
    years?: string | number;
    months?: number[];
    frequency?: number | string;
    collection?: string[];
    include_training?: boolean;
    s2_l2a_ndvi_enabled?: boolean;
    phenology_processing_enabled?: boolean;
    schedule_from_this_run?: boolean;
  };
  setPipelineRequest: (updater: (prev: any) => any) => void;
  scheduleTime: string;
  scheduleTimezoneLabel?: string;
  scheduleLocked: boolean;
  setScheduleLocked: (locked: boolean) => void;
  scheduleSaving?: boolean;
  applyMasterSchedule: () => void;
  autoRunEnabled: boolean;
  setAutoRunEnabled: (enabled: boolean) => void;
  disableMasterSchedule: () => void;
  startMasterPipeline: () => void;
  pipelineLoading?: boolean;
  autoSaveConfigUpdates?: (patch: Record<string, string>, reason?: string) => void;
  slugifyAoiNames?: (name: string | string[]) => string;
  /** ISO / backend next cron fire time */
  scheduleNextRunTime?: string | null;
  displayTimezone?: string;
  /** Last successful sync checkpoint from schedule API */
  scheduleCheckpoint?: {
    aoi?: string[];
    years?: number[];
    months?: number[];
    last_successful_sync_at?: string;
    source?: string;
  } | null;
  /** Advanced next imagery window from schedule API */
  scheduleNextWindow?: { years?: number[]; months?: number[] } | null;
  className?: string;
};

const ALL_AOI_VALUE = '__ALL_AOI__';
const PROVINCE_BALI_LABEL = 'Province Bali';

const CADENCE_OPTIONS = [
  { value: '15', label: 'Every 15 days' },
  { value: '30', label: 'Every 30 days (Recommended)' },
];

/** Mirrors Collection multi-select values previously sent to /api/pipelines/master */
const FUSION_STRATEGIES = [
  {
    value: 's1_hls',
    label: 'Sentinel-1 (SAR) + HLS Optical (Recommended)',
    collection: ['s1', 'HLSS30', 'HLSL30'],
    s2Enabled: false,
    pills: ['Sentinel-1 (S1)', 'HLS Sentinel-30 (HLSS30)', 'HLS Landsat-30 (HLSL30)'],
  },
  {
    value: 's1_hls_s2',
    label: 'Sentinel-1 + HLS Optical + Sentinel-2 L2A (S2) BOA',
    collection: ['s1', 'HLSS30', 'HLSL30', 's2'],
    s2Enabled: true,
    pills: [
      'Sentinel-1 (S1)',
      'HLS Sentinel-30 (HLSS30)',
      'HLS Landsat-30 (HLSL30)',
      'Sentinel-2 L2A (S2) BOA',
    ],
  },
] as const;

const YEAR_OPTIONS = (() => {
  const current = new Date().getFullYear();
  const years: number[] = [];
  for (let y = current; y >= current - 8; y -= 1) years.push(y);
  return years;
})();

const selectStyles = {
  control: (base: Record<string, unknown>) => ({
    ...base,
    minHeight: '36px',
    borderColor: '#cbd5e1',
    boxShadow: 'none',
    fontSize: '12px',
  }),
  multiValue: (base: Record<string, unknown>) => ({
    ...base,
    backgroundColor: '#2563eb',
    borderRadius: '6px',
  }),
  multiValueLabel: (base: Record<string, unknown>) => ({
    ...base,
    color: 'white',
    fontSize: '11px',
  }),
  multiValueRemove: (base: Record<string, unknown>) => ({
    ...base,
    color: 'white',
    ':hover': { backgroundColor: '#1d4ed8', color: 'white' },
  }),
  menu: (base: Record<string, unknown>) => ({ ...base, zIndex: 50 }),
};

const normalizeCollection = (raw: unknown): string[] => {
  if (Array.isArray(raw)) return raw.map((c) => String(c).trim()).filter(Boolean);
  if (typeof raw === 'string' && raw.trim()) return [raw.trim()];
  return [];
};

const resolveFusionStrategy = (collection: string[], s2Enabled?: boolean) => {
  const normalized = collection.map((c) => String(c).trim());
  const hasS2 =
    s2Enabled === true || normalized.some((c) => c.toLowerCase() === 's2');
  return hasS2 ? 's1_hls_s2' : 's1_hls';
};

const monthChipLabel = (m: number) => {
  const opt = monthOptions.find((o) => Number(o.value) === Number(m));
  if (!opt) return String(m);
  // "7 · July" style from reference
  return `${Number(m)} · ${String(opt.label).replace(/^\d+\s*-\s*/, '')}`;
};

export default function AutomatedScheduleCard({
  districts = [],
  districtsLoading,
  pipelineRequest,
  setPipelineRequest,
  scheduleTime,
  scheduleTimezoneLabel,
  scheduleLocked,
  setScheduleLocked,
  scheduleSaving,
  applyMasterSchedule,
  autoRunEnabled,
  setAutoRunEnabled,
  disableMasterSchedule,
  startMasterPipeline,
  pipelineLoading,
  autoSaveConfigUpdates,
  slugifyAoiNames,
  scheduleNextRunTime = null,
  displayTimezone,
  scheduleCheckpoint = null,
  scheduleNextWindow = null,
  className,
}: AutomatedScheduleCardProps) {
  const districtNames = useMemo(() => {
    return (districts || [])
      .map((d) => (typeof d === 'string' ? d : d?.name || d?.label))
      .filter((name): name is string => Boolean(name && String(name).trim()));
  }, [districts]);

  const aoiSelectOptions = useMemo<AoiOption[]>(
    () => [
      { value: '__GROUP_BALI__', label: 'Bali', isDisabled: true },
      { value: ALL_AOI_VALUE, label: PROVINCE_BALI_LABEL },
      { value: '__GROUP_DISTRICTS__', label: 'Districts', isDisabled: true },
      ...districtNames.map((district) => ({ value: district, label: district })),
    ],
    [districtNames],
  );

  const selectedAoi = useMemo(() => {
    const selected = Array.isArray(pipelineRequest.aoi) ? pipelineRequest.aoi.filter(Boolean) : [];
    if (districtNames.length > 0 && selected.length === districtNames.length) {
      const selectedSet = new Set(selected.map(String));
      if (districtNames.every((d) => selectedSet.has(d))) {
        return [{ value: ALL_AOI_VALUE, label: PROVINCE_BALI_LABEL }];
      }
    }
    return selected.map((aoi) => ({ value: String(aoi), label: String(aoi) }));
  }, [pipelineRequest.aoi, districtNames]);

  const selectedYear =
    String(pipelineRequest.years || new Date().getFullYear()).trim() ||
    String(new Date().getFullYear());
  const selectedMonths = useMemo(() => {
    const months = Array.isArray(pipelineRequest.months) ? pipelineRequest.months : [];
    if (months.length === 12 && months.every((m, i) => Number(m) === allMonthsValue[i])) {
      return [{ value: '__ALL_MONTHS__', label: 'All months (1–12)' }] as MonthOption[];
    }
    return months.map((m) => ({
      value: Number(m),
      label: monthChipLabel(Number(m)),
    })) as MonthOption[];
  }, [pipelineRequest.months]);

  const includeTraining = pipelineRequest.include_training !== false;
  const includePhenology = !!pipelineRequest.phenology_processing_enabled;
  const scheduleFromThisRun = pipelineRequest.schedule_from_this_run !== false;

  const frequency = String(clampFrequencyDays(pipelineRequest.frequency));
  const cadenceValue = CADENCE_OPTIONS.some((o) => o.value === frequency) ? frequency : frequency;

  const collection = useMemo(
    () => normalizeCollection(pipelineRequest.collection),
    [pipelineRequest.collection],
  );

  const fusionStrategy = useMemo(
    () => resolveFusionStrategy(collection, pipelineRequest.s2_l2a_ndvi_enabled),
    [collection, pipelineRequest.s2_l2a_ndvi_enabled],
  );

  const activeFusion = FUSION_STRATEGIES.find((s) => s.value === fusionStrategy) || FUSION_STRATEGIES[0];

  const nextWindowLabel = useMemo(() => {
    const years = scheduleNextWindow?.years || [];
    const months = scheduleNextWindow?.months || [];
    if (!years.length && !months.length) return null;
    const y = years[0];
    const m = months[0];
    if (y && m) return monthChipLabel(Number(m)).replace(/^(\d+)\s*·\s*/, `$1 · `) + ` ${y}`;
    if (y) return String(y);
    return null;
  }, [scheduleNextWindow]);

  const checkpointAoiLabel = useMemo(() => {
    const aoi = Array.isArray(scheduleCheckpoint?.aoi) ? scheduleCheckpoint.aoi.filter(Boolean) : [];
    if (!aoi.length) return null;
    if (aoi.length <= 2) return aoi.join(', ');
    return `${aoi.slice(0, 2).join(', ')} +${aoi.length - 2}`;
  }, [scheduleCheckpoint]);

  const nextRunLabel = useMemo(() => {
    if (!scheduleNextRunTime) return null;
    return formatScheduleBannerWhen(scheduleNextRunTime, displayTimezone || undefined);
  }, [scheduleNextRunTime, displayTimezone]);

  const canRunNow =
    Array.isArray(pipelineRequest.aoi) &&
    pipelineRequest.aoi.length > 0 &&
    Boolean(selectedYear) &&
    Array.isArray(pipelineRequest.months) &&
    pipelineRequest.months.length > 0;

  const noDistricts = !districtsLoading && districtNames.length === 0;

  const onMonthsChange = (selected: readonly MonthOption[] | null) => {
    const values = selected ? selected.map((opt) => opt.value) : [];
    if (values.includes('__ALL_MONTHS__')) {
      setPipelineRequest((prev) => ({ ...prev, months: [...allMonthsValue] }));
      return;
    }
    const monthNums = values
      .map((v) => (typeof v === 'number' ? v : parseInt(String(v), 10)))
      .filter((n) => Number.isFinite(n) && n >= 1 && n <= 12)
      .sort((a, b) => a - b);
    setPipelineRequest((prev) => ({ ...prev, months: monthNums }));
  };

  const persistAoi = (values: string[]) => {
    setPipelineRequest((prev) => ({ ...prev, aoi: values }));
    if (!autoSaveConfigUpdates || !slugifyAoiNames) return;
    const aoiSlug = slugifyAoiNames(values);
    autoSaveConfigUpdates(
      {
        BALI_AOI_NAMES: values.join(', '),
        AOI_SLUG: aoiSlug,
      },
      `AOI updated: ${values.join(', ')} (AOI_SLUG=${aoiSlug})`,
    );
  };

  const onAoiChange = (selected: readonly AoiOption[] | null) => {
    const values = selected ? selected.map((option) => option.value) : [];
    if (values.includes(ALL_AOI_VALUE)) {
      persistAoi([...districtNames]);
      return;
    }
    persistAoi(values.filter((v) => !v.startsWith('__')));
  };

  const onCadenceChange = (value: string) => {
    const days = clampFrequencyDays(value);
    setPipelineRequest((prev) => ({ ...prev, frequency: days }));
    if (!scheduleLocked) return;
    setScheduleLocked(false);
  };

  const onFusionStrategyChange = (value: string) => {
    const strategy = FUSION_STRATEGIES.find((s) => s.value === value) || FUSION_STRATEGIES[0];
    setPipelineRequest((prev) => ({
      ...prev,
      collection: [...strategy.collection],
      s2_l2a_ndvi_enabled: strategy.s2Enabled,
    }));
  };

  const handleRunNow = () => {
    if (scheduleFromThisRun && !autoRunEnabled) setAutoRunEnabled(true);
    startMasterPipeline();
  };

  const handleAutoRunToggle = (checked: boolean) => {
    setPipelineRequest((prev) => ({ ...prev, schedule_from_this_run: checked }));
    if (!checked && autoRunEnabled) {
      // Turning off per-run opt-in does not force-disable an already-armed schedule;
      // operator can still use Disable Auto-Run below.
    }
  };

  const aoiPlaceholder = districtsLoading
    ? 'Loading districts…'
    : districtNames.length === 0
      ? 'No districts found'
      : 'Select districts…';

  const monthsSelectOptionsLabeled = useMemo(() => {
    return monthsSelectOptions.map((group: { label: string; options: Array<{ value: number | string; label: string }> }) => ({
      ...group,
      options: group.options.map((opt) => {
        if (opt.value === '__ALL_MONTHS__') return opt;
        return { ...opt, label: monthChipLabel(Number(opt.value)) };
      }),
    }));
  }, []);

  const nextRunDisplay = useMemo(() => {
    if (!nextRunLabel) return null;
    // Reference style: "Aug 29, 2026 · 01:00 Asia/Jakarta (UTC+7)"
    return String(nextRunLabel).replace(/\s+at\s+/i, ' · ');
  }, [nextRunLabel]);

  return (
    <Card className={cn('border-slate-200 bg-white shadow-sm hover:shadow-sm', className)}>
      <CardHeader className="flex flex-row items-center justify-between gap-3 border-b border-slate-100 pb-4">
        <CardTitle className="flex items-center gap-2 text-sm font-bold text-slate-800">
          <Clock className="h-4 w-4 text-blue-600" />
          Automated Execution Schedule
        </CardTitle>
        <Button
          type="button"
          size="sm"
          className="h-9 shrink-0 bg-blue-600 text-white hover:bg-blue-700"
          disabled={pipelineLoading || !canRunNow}
          title={
            !canRunNow
              ? 'Select target region, year, and at least one month first'
              : scheduleFromThisRun
                ? 'Run pipeline and schedule next auto-run from success'
                : 'One-shot run (does not update cron)'
          }
          onClick={handleRunNow}
        >
          <Play className="h-3.5 w-3.5" />
          {pipelineLoading ? 'Starting…' : 'Run Pipeline Now'}
        </Button>
      </CardHeader>

      <CardContent className="space-y-0 p-0">
        {/* 1 · Configure this run */}
        <section className="space-y-4 px-5 py-5">
          <h3 className="text-[11px] font-bold uppercase tracking-[0.08em] text-slate-900">
            1 · Configure this run
          </h3>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            <div className="lg:col-span-5">
              <label className="mb-1.5 block text-[11px] font-bold uppercase tracking-wide text-slate-500">
                Target Region
              </label>
              {noDistricts ? (
                <div className="flex min-h-9 items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" aria-hidden />
                  <p>
                    No districts found for this source. Check the AOI / region source — the pipeline
                    can’t run without at least one district.
                  </p>
                </div>
              ) : (
                <ReactSelect
                  isMulti
                  isDisabled={districtsLoading}
                  isLoading={districtsLoading}
                  options={aoiSelectOptions}
                  value={selectedAoi}
                  onChange={onAoiChange}
                  placeholder={aoiPlaceholder}
                  className="text-xs"
                  classNamePrefix="aoi-select"
                  styles={{
                    ...selectStyles,
                    option: (base, state) => ({
                      ...base,
                      fontSize: '12px',
                      backgroundColor: state.isDisabled
                        ? '#f1f5f9'
                        : state.isFocused
                          ? '#eff6ff'
                          : 'white',
                      color: state.isDisabled ? '#64748b' : '#0f172a',
                      fontWeight: state.isDisabled ? 600 : 400,
                    }),
                  }}
                />
              )}
            </div>

            <div className="lg:col-span-2">
              <label className="mb-1.5 block text-[11px] font-bold uppercase tracking-wide text-slate-500">
                Year
              </label>
              <Select
                value={selectedYear}
                onValueChange={(value) => setPipelineRequest((prev) => ({ ...prev, years: value }))}
              >
                <SelectTrigger className="h-9 border-slate-300 bg-white text-xs">
                  <SelectValue placeholder="Select year" />
                </SelectTrigger>
                <SelectContent>
                  {YEAR_OPTIONS.map((year) => (
                    <SelectItem key={year} value={String(year)} className="text-xs">
                      {year}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="lg:col-span-5">
              <label className="mb-1.5 block text-[11px] font-bold uppercase tracking-wide text-slate-500">
                Months
              </label>
              <ReactSelect
                isMulti
                closeMenuOnSelect={false}
                hideSelectedOptions={false}
                options={monthsSelectOptionsLabeled}
                value={selectedMonths}
                onChange={onMonthsChange}
                placeholder="Select months…"
                className="text-xs"
                classNamePrefix="month-select"
                styles={{
                  ...selectStyles,
                  option: (base, state) => ({
                    ...base,
                    fontSize: '12px',
                    backgroundColor: state.isSelected
                      ? '#dbeafe'
                      : state.isFocused
                        ? '#eff6ff'
                        : 'white',
                    color: state.isSelected ? '#1d4ed8' : '#0f172a',
                  }),
                }}
              />
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-[11px] font-bold uppercase tracking-wide text-slate-500">
              Satellite Fusion Strategy
            </label>
            <Select value={fusionStrategy} onValueChange={onFusionStrategyChange}>
              <SelectTrigger className="h-9 border-slate-300 bg-white text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {FUSION_STRATEGIES.map((opt) => (
                  <SelectItem key={opt.value} value={opt.value} className="text-xs">
                    {opt.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
              <span className="font-medium text-slate-600">Includes:</span>
              {activeFusion.pills.map((pill) => (
                <span
                  key={pill}
                  className="inline-flex items-center rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600"
                >
                  {pill}
                </span>
              ))}
            </p>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="flex min-h-9 items-center rounded-lg border border-slate-200 bg-slate-50/80 px-3 py-2">
              <CheckboxField
                id="include-training-step"
                checked={includeTraining}
                label="Include training step"
                onChange={(checked) =>
                  setPipelineRequest((prev) => ({ ...prev, include_training: checked }))
                }
              />
            </div>
            <div className="flex min-h-9 items-center rounded-lg border border-slate-200 bg-slate-50/80 px-3 py-2">
              <CheckboxField
                id="include-phenology-step"
                checked={includePhenology}
                label={
                  <span>
                    <span className="font-medium">Include phenology (Step 4)</span>
                    <span className="mt-0.5 block text-[11px] font-normal text-slate-500">
                      {includePhenology
                        ? '1 → 2 → 3 → 4 → publish'
                        : '1 → 2 → 3 → publish'}
                    </span>
                  </span>
                }
                onChange={(checked) =>
                  setPipelineRequest((prev) => ({
                    ...prev,
                    phenology_processing_enabled: checked,
                  }))
                }
              />
            </div>
          </div>
        </section>

        {/* 2 · Auto-run from this completion */}
        <section className="border-t border-slate-200 px-5 py-4">
          <SwitchField
            id="schedule-from-this-run"
            checked={scheduleFromThisRun}
            className="items-start gap-3"
            label={
              <span>
                <span className="block text-sm font-semibold text-slate-900">
                  2 · Auto-run from this completion
                </span>
                <span className="mt-0.5 block text-[12px] font-normal leading-snug text-slate-500">
                  When on, a successful run above saves this exact configuration and schedules the
                  next run automatically.
                </span>
              </span>
            }
            onChange={handleAutoRunToggle}
          />
        </section>

        {/* Sync cadence + next run */}
        <section className="border-t border-slate-200 px-5 py-4">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 md:items-end">
            <div>
              <label className="mb-1.5 block text-[11px] font-bold uppercase tracking-wide text-slate-500">
                Sync Cadence
              </label>
              <Select
                value={cadenceValue}
                onValueChange={onCadenceChange}
                disabled={scheduleLocked || scheduleSaving}
              >
                <SelectTrigger className="h-9 border-slate-300 bg-white text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {CADENCE_OPTIONS.map((opt) => (
                    <SelectItem key={opt.value} value={opt.value} className="text-xs">
                      {opt.label}
                    </SelectItem>
                  ))}
                  {!CADENCE_OPTIONS.some((o) => o.value === frequency) ? (
                    <SelectItem value={frequency} className="text-xs">
                      Every {frequency} days (custom)
                    </SelectItem>
                  ) : null}
                </SelectContent>
              </Select>
              <p className="mt-1.5 text-[11px] text-slate-400">
                Composite + schedule interval · min {MIN_FREQUENCY_DAYS}d · wall-clock{' '}
                {scheduleTime}
                {scheduleTimezoneLabel ? ` (${scheduleTimezoneLabel})` : ''}
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                {scheduleLocked ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-7 border-slate-200 text-[11px]"
                    disabled={scheduleSaving}
                    onClick={() => setScheduleLocked(false)}
                  >
                    Change Schedule
                  </Button>
                ) : (
                  <Button
                    type="button"
                    size="sm"
                    className="h-7 bg-blue-600 text-[11px] text-white hover:bg-blue-700"
                    disabled={scheduleSaving}
                    onClick={applyMasterSchedule}
                  >
                    {scheduleSaving ? 'Saving…' : 'Lock & Apply'}
                  </Button>
                )}
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="h-7 border-slate-200 text-[11px]"
                  disabled={scheduleSaving}
                  onClick={() => {
                    const next = !autoRunEnabled;
                    setAutoRunEnabled(next);
                    if (next) applyMasterSchedule();
                    else disableMasterSchedule();
                  }}
                >
                  {autoRunEnabled ? 'Disable Auto-Run' : 'Enable Auto-Run'}
                </Button>
              </div>
            </div>

            <div className="flex min-h-[56px] flex-col justify-center rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-3">
              {pipelineLoading ? (
                <p className="text-xs leading-relaxed text-slate-600">
                  <span className="font-semibold text-slate-800">Pipeline run started.</span>{' '}
                  {scheduleFromThisRun
                    ? 'On success, next auto-run will use last success + Sync Cadence.'
                    : 'One-shot run — cron schedule will not change.'}
                </p>
              ) : nextRunDisplay ? (
                <div className="space-y-1">
                  <p className="text-xs leading-relaxed text-slate-600">
                    Next scheduled run:{' '}
                    <span className="font-mono text-[12px] font-semibold text-slate-900">
                      {nextRunDisplay}
                    </span>
                  </p>
                  {(checkpointAoiLabel || nextWindowLabel) && (
                    <p className="text-[11px] text-slate-500">
                      {checkpointAoiLabel ? <>Scope: {checkpointAoiLabel}</> : null}
                      {checkpointAoiLabel && nextWindowLabel ? ' · ' : null}
                      {nextWindowLabel ? <>Next window: {nextWindowLabel}</> : null}
                    </p>
                  )}
                </div>
              ) : scheduleFromThisRun ? (
                <p className="text-xs leading-relaxed text-slate-500">
                  No next run yet. Complete a successful Run Pipeline Now to arm the schedule (
                  last success + {frequency} days).
                </p>
              ) : (
                <p className="text-xs leading-relaxed text-slate-500">
                  Auto-run from completion is off. This Run Pipeline Now is one-shot only.
                </p>
              )}
            </div>
          </div>
        </section>
      </CardContent>
    </Card>
  );
}
