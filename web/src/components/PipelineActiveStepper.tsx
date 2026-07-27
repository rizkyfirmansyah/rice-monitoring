import React, { useMemo } from 'react';
import { CheckCircle2, Circle, Loader2, Pause, RotateCcw, SkipForward, XCircle } from 'lucide-react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

export type PipelineLike = {
  status?: string;
  current_step?: number;
  currentStep?: number;
  steps?: Array<{ name?: string; type?: string }>;
  results?: Record<string, { status?: string; job_id?: number | string }>;
  pipeline_name?: string;
  id?: number | string;
  config?: Record<string, unknown>;
  error?: string;
  created_at?: string;
  updated_at?: string;
};

type StepKey = 'ingest' | 'preprocess' | 'classify' | 'phenology' | 'publish';

type StepState = 'completed' | 'running' | 'pending' | 'failed' | 'skipped';

type StepVisual = {
  key: StepKey;
  label: string;
  code: string;
  optional: boolean;
  state: StepState;
  enabled: boolean;
  loading: boolean;
};

const DISPLAY_STEPS: Array<{
  key: StepKey;
  label: string;
  code: string;
  optional?: boolean;
  match: RegExp[];
}> = [
  {
    key: 'ingest',
    label: '1. Data Ingestion',
    code: 'sentinel_download',
    match: [/sentinel_download/i, /download/i, /ingest/i],
  },
  {
    key: 'preprocess',
    label: '2. Preprocessing',
    code: 'raster_prep',
    match: [/rs_preprocessing/i, /preprocess/i, /raster_prep/i, /hls/i],
  },
  {
    key: 'classify',
    label: '3. Classification',
    code: 'rice_inference',
    // Exact-ish: rice_inference step name, not rice_phenology
    match: [/^rice_inference$/i, /class_xgb/i],
  },
  {
    key: 'phenology',
    label: '4. Phenology',
    code: 'phenology_classification',
    optional: true,
    match: [/phenology/i, /rice_phenology/i],
  },
  {
    key: 'publish',
    label: '5. Auto-Publish',
    code: 'publish_wms',
    match: [/geoserver_publish/i, /publish/i, /wms/i],
  },
];

function normalizeStatus(value?: string) {
  return String(value || '').toLowerCase();
}

function isFailedStatus(st: string) {
  return st === 'failed' || st === 'error' || st === 'cancelled';
}

function isCompletedStatus(st: string) {
  return st === 'completed' || st === 'success' || st === 'published';
}

function stepIdentity(step?: { name?: string; type?: string }) {
  return `${step?.name || ''} ${step?.type || ''}`.trim();
}

function findAllPipelineStepIndexes(
  steps: Array<{ name?: string; type?: string }>,
  matchers: RegExp[],
  key: StepKey,
): number[] {
  const indexes: number[] = [];
  steps.forEach((s, i) => {
    const name = String(s?.name || '');
    const type = String(s?.type || '');
    const identity = stepIdentity(s);
    if (key === 'classify') {
      if (/phenology/i.test(name)) return;
      if (/^rice_inference$/i.test(name) || (/rice_inference/i.test(type) && !/phenology/i.test(name))) {
        indexes.push(i);
      }
      return;
    }
    if (matchers.some((re) => re.test(name) || re.test(type) || re.test(identity))) {
      indexes.push(i);
    }
  });
  return indexes;
}

function findPipelineStepIndex(
  steps: Array<{ name?: string; type?: string }>,
  matchers: RegExp[],
  key: StepKey,
  results?: Record<string, { status?: string }>,
): number {
  const indexes = findAllPipelineStepIndexes(steps, matchers, key);
  if (indexes.length === 0) return -1;
  if (key === 'publish' && results) {
    const failedIdx = indexes.find((i) =>
      isFailedStatus(normalizeStatus(results?.[steps[i]?.name || '']?.status)),
    );
    if (failedIdx != null) return failedIdx;
  }
  return indexes[indexes.length - 1];
}

function resolveStepStates(
  pipeline?: PipelineLike | null,
  phenologyEnabled = false,
): Array<Omit<StepVisual, 'enabled' | 'loading'>> {
  const steps = Array.isArray(pipeline?.steps) ? pipeline.steps : [];
  const results = pipeline?.results && typeof pipeline.results === 'object' ? pipeline.results : {};
  const overall = normalizeStatus(pipeline?.status);
  const currentIdx =
    typeof pipeline?.current_step === 'number'
      ? pipeline.current_step
      : typeof pipeline?.currentStep === 'number'
        ? pipeline.currentStep
        : -1;

  if (steps.length === 0) {
    const active = overall === 'running' || overall === 'pending';
    const done = overall === 'completed';
    const failed = isFailedStatus(overall);
    return DISPLAY_STEPS.map((step, idx) => {
      if (step.optional && !phenologyEnabled) {
        return {
          key: step.key,
          label: step.label,
          code: step.code,
          optional: true,
          state: 'skipped' as const,
        };
      }
      if (done) {
        return {
          key: step.key,
          label: step.label,
          code: step.code,
          optional: !!step.optional,
          state: 'completed' as const,
        };
      }
      if (failed && idx === 0) {
        return {
          key: step.key,
          label: step.label,
          code: step.code,
          optional: !!step.optional,
          state: 'failed' as const,
        };
      }
      if (!active && !failed) {
        return {
          key: step.key,
          label: step.label,
          code: step.code,
          optional: !!step.optional,
          state: 'pending' as const,
        };
      }
      if (active && idx === 0) {
        return {
          key: step.key,
          label: step.label,
          code: step.code,
          optional: !!step.optional,
          state: 'running' as const,
        };
      }
      return {
        key: step.key,
        label: step.label,
        code: step.code,
        optional: !!step.optional,
        state: 'pending' as const,
      };
    });
  }

  return DISPLAY_STEPS.map((display) => {
    const matchedIdx = findPipelineStepIndex(steps, display.match, display.key, results);
    const optional = !!display.optional;

    if (matchedIdx < 0) {
      // Optional phenology absent from this run → skipped
      if (optional) {
        return {
          key: display.key,
          label: display.label,
          code: display.code,
          optional: true,
          state: 'skipped' as const,
        };
      }
      // Required step missing from definition — pending unless whole run finished somehow
      if (overall === 'completed') {
        return {
          key: display.key,
          label: display.label,
          code: display.code,
          optional: false,
          state: 'completed' as const,
        };
      }
      return {
        key: display.key,
        label: display.label,
        code: display.code,
        optional: false,
        state: 'pending' as const,
      };
    }

    const stepName = steps[matchedIdx]?.name || '';
    const st = normalizeStatus(results?.[stepName]?.status);

    if (isFailedStatus(st) || (isFailedStatus(overall) && matchedIdx === currentIdx && !isCompletedStatus(st))) {
      return {
        key: display.key,
        label: display.label,
        code: display.code,
        optional,
        state: 'failed' as const,
      };
    }
    if (isCompletedStatus(st) || (overall === 'completed' && matchedIdx <= currentIdx)) {
      return {
        key: display.key,
        label: display.label,
        code: display.code,
        optional,
        state: 'completed' as const,
      };
    }
    if (matchedIdx === currentIdx || st === 'running' || st === 'pending') {
      // Prefer running only when overall is active; if overall failed, treat as failed above
      if (overall === 'running' || overall === 'pending' || st === 'running') {
        return {
          key: display.key,
          label: display.label,
          code: display.code,
          optional,
          state: 'running' as const,
        };
      }
    }
    if (overall === 'completed') {
      return {
        key: display.key,
        label: display.label,
        code: display.code,
        optional,
        state: 'completed' as const,
      };
    }
    if (matchedIdx < currentIdx) {
      return {
        key: display.key,
        label: display.label,
        code: display.code,
        optional,
        state: 'completed' as const,
      };
    }
    return {
      key: display.key,
      label: display.label,
      code: display.code,
      optional,
      state: 'pending' as const,
    };
  });
}

type PipelineActiveStepperProps = {
  pipeline?: PipelineLike | null;
  recentPipelines?: PipelineLike[];
  targetLabel?: string;
  canTriggerSteps?: boolean;
  phenologyOptionalEnabled?: boolean;
  step1Enabled?: boolean;
  step2Enabled?: boolean;
  step3Enabled?: boolean;
  step4Enabled?: boolean;
  step5Enabled?: boolean;
  step1Loading?: boolean;
  step2Loading?: boolean;
  step3Loading?: boolean;
  step4Loading?: boolean;
  step5Loading?: boolean;
  onRunStep1?: () => void;
  onRunStep2?: () => void;
  onRunStep3?: () => void;
  onRunStep4?: () => void;
  onRunStep5?: () => void;
  onCancelPipeline?: () => void;
  onRefresh?: () => void;
  className?: string;
};

export default function PipelineActiveStepper({
  pipeline,
  recentPipelines = [],
  targetLabel,
  canTriggerSteps = false,
  phenologyOptionalEnabled = false,
  step1Enabled = true,
  step2Enabled = false,
  step3Enabled = false,
  step4Enabled = false,
  step5Enabled = false,
  step1Loading = false,
  step2Loading = false,
  step3Loading = false,
  step4Loading = false,
  step5Loading = false,
  onRunStep1,
  onRunStep2,
  onRunStep3,
  onRunStep4,
  onRunStep5,
  onCancelPipeline,
  onRefresh,
  className,
}: PipelineActiveStepperProps) {
  const activePipeline = useMemo(() => {
    const candidates = [pipeline, ...(recentPipelines || [])].filter(Boolean);
    const running = candidates.find((p) =>
      ['running', 'pending'].includes(normalizeStatus(p?.status)),
    );
    if (running) return running;

    // Prefer newest run so Execution Audit failures (e.g. publish failed) reflect here
    const sorted = [...candidates].sort((a, b) => {
      const aId = Number(a?.id) || 0;
      const bId = Number(b?.id) || 0;
      if (aId !== bId) return bId - aId;
      const aT = Date.parse(String(a?.created_at || a?.updated_at || '')) || 0;
      const bT = Date.parse(String(b?.created_at || b?.updated_at || '')) || 0;
      return bT - aT;
    });
    return sorted[0] || null;
  }, [pipeline, recentPipelines]);

  const visuals = useMemo(() => {
    const base = resolveStepStates(activePipeline, phenologyOptionalEnabled);
    const enableMap: Record<StepKey, boolean> = {
      ingest: !!step1Enabled,
      preprocess: !!step2Enabled,
      classify: !!step3Enabled,
      phenology: !!step4Enabled,
      publish: !!step5Enabled,
    };
    const loadingMap: Record<StepKey, boolean> = {
      ingest: !!step1Loading,
      preprocess: !!step2Loading,
      classify: !!step3Loading,
      phenology: !!step4Loading,
      publish: !!step5Loading,
    };
    return base.map((step) => ({
      ...step,
      enabled: canTriggerSteps && enableMap[step.key] && step.state !== 'skipped',
      loading: loadingMap[step.key],
    }));
  }, [
    activePipeline,
    canTriggerSteps,
    phenologyOptionalEnabled,
    step1Enabled,
    step2Enabled,
    step3Enabled,
    step4Enabled,
    step5Enabled,
    step1Loading,
    step2Loading,
    step3Loading,
    step4Loading,
    step5Loading,
  ]);

  const status = normalizeStatus(activePipeline?.status);
  const isRunning = status === 'running' || status === 'pending';
  const isFailed = isFailedStatus(status);

  const handlers: Record<StepKey, (() => void) | undefined> = {
    ingest: onRunStep1,
    preprocess: onRunStep2,
    classify: onRunStep3,
    phenology: onRunStep4,
    publish: onRunStep5,
  };

  return (
    <Card className={cn('border-slate-200 bg-white shadow-sm hover:shadow-sm', className)}>
      <CardHeader className="border-b border-slate-100 pb-3">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <CardTitle className="text-xs font-bold uppercase tracking-wider text-slate-900">
                Active Execution Pipeline
              </CardTitle>
              {activePipeline?.id != null ? (
                <span
                  className={cn(
                    'rounded border px-2 py-0.5 font-mono text-[11px] font-bold',
                    isFailed && 'border-rose-200 bg-rose-50 text-rose-700',
                    isRunning && 'border-blue-200 bg-blue-50 text-blue-700',
                    status === 'completed' && 'border-emerald-200 bg-emerald-50 text-emerald-700',
                    !isFailed && !isRunning && status !== 'completed' && 'border-slate-200 bg-slate-50 text-slate-600',
                  )}
                >
                  Run #{activePipeline.id}
                  {isFailed ? ' · Failed' : status === 'completed' ? ' · Completed' : isRunning ? ' · Running' : ''}
                </span>
              ) : null}
            </div>
            <p className="mt-0.5 text-xs text-slate-500">
              {targetLabel ? `Target: ${targetLabel}` : 'Select schedule inputs, then run a step or full pipeline'}
              {' · '}
              Flow: 1 → 2 → 3 → {phenologyOptionalEnabled ? '4 (phenology) → ' : ''}5
              {' · '}
              Phenology is optional
            </p>
          </div>
          <div className="flex items-center gap-2">
            {isRunning && onCancelPipeline ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-8 border-amber-300 bg-amber-50 text-xs text-amber-800 hover:bg-amber-100"
                onClick={onCancelPipeline}
              >
                <Pause className="h-3.5 w-3.5" />
                Pause Run
              </Button>
            ) : null}
            {onRefresh ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-8 border-slate-200 text-xs"
                onClick={onRefresh}
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Refresh
              </Button>
            ) : null}
          </div>
        </div>
      </CardHeader>
      <CardContent className="pt-4">
        {!canTriggerSteps ? (
          <p className="mb-3 text-xs text-amber-700">
            Select target region, year, and month in Automated Execution Schedule before triggering steps.
          </p>
        ) : null}
        <div className="grid grid-cols-1 gap-3 text-center text-xs sm:grid-cols-2 lg:grid-cols-5">
          {visuals.map((step) => {
            const completed = step.state === 'completed';
            const failed = step.state === 'failed';
            const skipped = step.state === 'skipped';
            const running = (step.state === 'running' || step.loading) && !failed && !skipped;
            const clickable =
              step.enabled && !step.loading && !skipped && typeof handlers[step.key] === 'function';

            return (
              <button
                key={step.key}
                type="button"
                disabled={!clickable}
                onClick={() => handlers[step.key]?.()}
                title={
                  skipped
                    ? 'Phenology skipped for this run (optional)'
                    : failed
                      ? `${step.label} failed — click to re-run`
                      : clickable
                        ? `Review ${step.label}`
                        : step.enabled
                          ? 'Step is busy'
                          : 'Complete prior inputs/steps to enable'
                }
                className={cn(
                  'relative flex flex-col items-center justify-center gap-1 rounded-lg border p-3 transition',
                  completed && 'border-emerald-300 bg-emerald-50 text-emerald-800',
                  failed && 'border-2 border-rose-400 bg-rose-50 text-rose-800 shadow-sm',
                  running && 'border-2 border-blue-600 bg-blue-50 text-blue-800 shadow-md',
                  skipped &&
                    'border border-dashed border-slate-300 bg-slate-50/80 text-slate-400 opacity-90',
                  !completed &&
                    !running &&
                    !failed &&
                    !skipped &&
                    'border-slate-200 bg-slate-50 text-slate-500',
                  clickable && 'cursor-pointer hover:shadow',
                  !clickable && 'cursor-not-allowed',
                )}
              >
                {failed ? (
                  <span className="absolute right-2 top-2 rounded-full bg-rose-600 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide text-white">
                    Failed
                  </span>
                ) : null}
                {skipped ? (
                  <span className="absolute right-2 top-2 rounded-full border border-slate-300 bg-white px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide text-slate-500">
                    Optional
                  </span>
                ) : null}

                {completed ? (
                  <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                ) : failed ? (
                  <XCircle className="h-4 w-4 text-rose-600" />
                ) : running ? (
                  <Loader2 className="h-4 w-4 animate-spin text-blue-600" />
                ) : skipped ? (
                  <SkipForward className="h-4 w-4 text-slate-400" />
                ) : (
                  <Circle className="h-4 w-4 text-slate-300" />
                )}

                <span
                  className={cn(
                    'font-bold leading-snug',
                    completed && 'text-emerald-800',
                    failed && 'text-rose-800',
                    running && 'text-blue-800',
                    skipped && 'text-slate-500',
                    !completed && !failed && !running && !skipped && 'text-slate-800',
                  )}
                >
                  {step.label}
                  {step.optional ? (
                    <span className="ml-1 text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                      (optional)
                    </span>
                  ) : null}
                </span>
                <span
                  className={cn(
                    'font-mono text-[10px] font-medium',
                    completed && 'text-emerald-600',
                    failed && 'font-bold text-rose-600',
                    running && 'font-bold text-blue-600',
                    skipped && 'text-slate-400',
                    !completed && !failed && !running && !skipped && 'text-slate-400',
                  )}
                >
                  {step.code}
                </span>
              </button>
            );
          })}
        </div>
      </CardContent>
    </Card>
  );
}
