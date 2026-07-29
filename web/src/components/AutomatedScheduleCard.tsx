import React, { useMemo } from 'react';
import ReactSelect from 'react-select';
import { Clock, Play, Info } from 'lucide-react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { CheckboxField } from '@/components/ui/checkbox-field';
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
  className?: string;
};

const ALL_AOI_VALUE = '__ALL_AOI__';
const PROVINCE_BALI_LABEL = 'Province Bali';

const CADENCE_OPTIONS = [
  { value: '15', label: 'Every 15 Days' },
  { value: '30', label: 'Every 30 Days (Recommended)' },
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

  const selectedYear = String(pipelineRequest.years || new Date().getFullYear()).trim() || String(new Date().getFullYear());
  const selectedMonths = useMemo(() => {
    const months = Array.isArray(pipelineRequest.months) ? pipelineRequest.months : [];
    if (months.length === 12 && months.every((m, i) => Number(m) === allMonthsValue[i])) {
      return [{ value: '__ALL_MONTHS__', label: 'All months (1–12)' }] as MonthOption[];
    }
    return months
      .map((m) => monthOptions.find((opt) => Number(opt.value) === Number(m)))
      .filter(Boolean) as MonthOption[];
  }, [pipelineRequest.months]);

  const includeTraining = pipelineRequest.include_training !== false;
  const includePhenology = !!pipelineRequest.phenology_processing_enabled;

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

  const imageryFetchLabel = useMemo(() => {
    if (fusionStrategy === 's1_hls_s2') return 'Sentinel-1, HLS & Sentinel-2 imagery';
    return 'Sentinel-1 & HLS imagery';
  }, [fusionStrategy]);

  const nextRunLabel = useMemo(() => {
    if (!scheduleNextRunTime) return null;
    return formatScheduleBannerWhen(scheduleNextRunTime, displayTimezone || undefined);
  }, [scheduleNextRunTime, displayTimezone]);

  const showScheduleInfoBanner = Boolean(autoRunEnabled || pipelineLoading || nextRunLabel);

  const canRunNow =
    Array.isArray(pipelineRequest.aoi) &&
    pipelineRequest.aoi.length > 0 &&
    Boolean(selectedYear) &&
    Array.isArray(pipelineRequest.months) &&
    pipelineRequest.months.length > 0;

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
    if (!autoRunEnabled) setAutoRunEnabled(true);
    startMasterPipeline();
  };

  const aoiPlaceholder = districtsLoading
    ? 'Loading districts…'
    : districtNames.length === 0
      ? 'No districts found'
      : 'Select districts…';

  return (
    <Card className={cn('border-slate-200 bg-white shadow-sm hover:shadow-sm', className)}>
      <CardHeader className="flex flex-col gap-3 border-b border-slate-100 sm:flex-row sm:items-center sm:justify-between">
        <CardTitle className="flex items-center gap-2 text-sm font-bold text-slate-800">
          <Clock className="h-4 w-4 text-blue-600" />
          Automated Execution Schedule
        </CardTitle>
        <Button
          type="button"
          size="sm"
          className="h-9 bg-blue-600 text-white hover:bg-blue-700"
          disabled={pipelineLoading || !canRunNow}
          title={
            !canRunNow
              ? 'Select target region, year, and at least one month first'
              : includePhenology
                ? 'Run full pipeline including optional phenology (1→2→3→4→publish)'
                : 'Run pipeline without phenology (1→2→3→publish)'
          }
          onClick={handleRunNow}
        >
          <Play className="h-3.5 w-3.5" />
          {pipelineLoading ? 'Starting…' : 'Run Pipeline Now'}
        </Button>
      </CardHeader>

      <CardContent className="space-y-4 pt-4">
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <div>
            <label className="mb-1.5 block text-xs font-bold uppercase tracking-wide text-slate-500">
              Target Region
            </label>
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
                control: (base) => ({
                  ...base,
                  minHeight: '36px',
                  borderColor: '#cbd5e1',
                  boxShadow: 'none',
                  fontSize: '12px',
                }),
                multiValue: (base) => ({
                  ...base,
                  backgroundColor: '#2563eb',
                  borderRadius: '6px',
                }),
                multiValueLabel: (base) => ({
                  ...base,
                  color: 'white',
                  fontSize: '11px',
                }),
                multiValueRemove: (base) => ({
                  ...base,
                  color: 'white',
                  ':hover': { backgroundColor: '#1d4ed8', color: 'white' },
                }),
                menu: (base) => ({ ...base, zIndex: 50 }),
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
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-bold uppercase tracking-wide text-slate-500">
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
                    Every {frequency} Days (custom)
                  </SelectItem>
                ) : null}
              </SelectContent>
            </Select>
            <p className="mt-1 text-[11px] text-slate-400">
              Minimum {MIN_FREQUENCY_DAYS} days · schedule {scheduleTime}
              {scheduleTimezoneLabel ? ` (${scheduleTimezoneLabel})` : ''}
            </p>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-bold uppercase tracking-wide text-slate-500">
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
            <div className="mt-2 flex flex-wrap gap-1.5">
              {activeFusion.pills.map((pill) => (
                <span
                  key={pill}
                  className="inline-flex items-center rounded-md bg-blue-600 px-2 py-0.5 text-[11px] font-medium text-white"
                >
                  {pill}
                </span>
              ))}
            </div>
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
        </div>

        <div className="grid grid-cols-1 gap-4 border-t border-slate-100 pt-4 md:grid-cols-3">
          <div>
            <label className="mb-1.5 block text-xs font-bold uppercase tracking-wide text-slate-500">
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

          <div>
            <label className="mb-1.5 block text-xs font-bold uppercase tracking-wide text-slate-500">
              Months
            </label>
            <ReactSelect
              isMulti
              closeMenuOnSelect={false}
              hideSelectedOptions={false}
              options={monthsSelectOptions}
              value={selectedMonths}
              onChange={onMonthsChange}
              placeholder="Select months…"
              className="text-xs"
              classNamePrefix="month-select"
              styles={{
                control: (base) => ({
                  ...base,
                  minHeight: '36px',
                  borderColor: '#cbd5e1',
                  boxShadow: 'none',
                  fontSize: '12px',
                }),
                multiValue: (base) => ({
                  ...base,
                  backgroundColor: '#2563eb',
                  borderRadius: '6px',
                }),
                multiValueLabel: (base) => ({
                  ...base,
                  color: 'white',
                  fontSize: '11px',
                }),
                multiValueRemove: (base) => ({
                  ...base,
                  color: 'white',
                  ':hover': { backgroundColor: '#1d4ed8', color: 'white' },
                }),
                menu: (base) => ({ ...base, zIndex: 50 }),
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

          <div>
            <label className="mb-1.5 block text-xs font-bold uppercase tracking-wide text-slate-500">
              Training
            </label>
            <div className="flex h-9 items-center rounded-lg border border-slate-200 bg-slate-50 px-3">
              <CheckboxField
                id="include-training-step"
                checked={includeTraining}
                label="Include training step"
                onChange={(checked) =>
                  setPipelineRequest((prev) => ({ ...prev, include_training: checked }))
                }
              />
            </div>
          </div>

          <div className="md:col-span-2">
            <label className="mb-1.5 block text-xs font-bold uppercase tracking-wide text-slate-500">
              Phenology (optional)
            </label>
            <div className="flex min-h-9 items-center rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
              <CheckboxField
                id="include-phenology-step"
                checked={includePhenology}
                label={
                  <span>
                    <span className="font-medium">Include phenology (optional Step 4)</span>
                    <span className="mt-0.5 block text-[11px] font-normal text-slate-500">
                      {includePhenology
                        ? 'Flow: 1 → 2 → 3 (classification) → 4 (phenology) → publish'
                        : 'Flow: 1 → 2 → 3 (classification) → publish (skips optional phenology)'}
                    </span>
                  </span>
                }
                onChange={(checked) =>
                  setPipelineRequest((prev) => ({ ...prev, phenology_processing_enabled: checked }))
                }
              />
            </div>
          </div>
        </div>

        {showScheduleInfoBanner ? (
          <div className="flex items-start gap-2.5 rounded-lg border border-slate-700/50 bg-slate-900 px-3 py-3 text-xs text-slate-300">
            <span className="mt-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-emerald-500/20 text-emerald-400">
              <Info className="h-3 w-3" aria-hidden />
            </span>
            <p className="leading-relaxed">
              {pipelineLoading ? (
                <>
                  <span className="font-semibold text-slate-100">Pipeline run started.</span>{' '}
                </>
              ) : null}
              {nextRunLabel ? (
                <>
                  Next run scheduled for <strong className="font-semibold text-white">{nextRunLabel}</strong>.
                </>
              ) : autoRunEnabled ? (
                <>
                  Auto-run is enabled
                  {scheduleTime ? (
                    <>
                      {' '}
                      (daily at <strong className="font-semibold text-white">{scheduleTime}</strong>
                      {scheduleTimezoneLabel ? ` ${scheduleTimezoneLabel}` : ''}).
                    </>
                  ) : (
                    '.'
                  )}
                </>
              ) : (
                <>Auto-run is off. Use Run Pipeline Now for a one-off execution.</>
              )}{' '}
              Automatically fetches new {imageryFetchLabel}.
            </p>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
