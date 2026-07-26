import React, { useMemo } from 'react';
import { CheckCircle2, Circle, Loader2, Pause, RotateCcw } from 'lucide-react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

export type PipelineLike = {
  status?: string;
  current_step?: number;
  currentStep?: number;
  steps?: Array<{ name?: string; type?: string }>;
  results?: Record<string, { status?: string }>;
  pipeline_name?: string;
  id?: number | string;
  config?: Record<string, unknown>;
};

type StepKey = 'ingest' | 'preprocess' | 'model' | 'classify' | 'publish';

type StepVisual = {
  key: StepKey;
  label: string;
  code: string;
  state: 'completed' | 'running' | 'pending';
  enabled: boolean;
  loading: boolean;
};

const DISPLAY_STEPS: Array<{ key: StepKey; label: string; code: string; match: RegExp[] }> = [
  { key: 'ingest', label: '1. Data Ingestion', code: 'sentinel_download', match: [/download/i, /sentinel/i, /ingest/i] },
  { key: 'preprocess', label: '2. Preprocessing', code: 'raster_prep', match: [/preprocess/i, /rs_mapper/i, /hls/i] },
  { key: 'model', label: '3. Phenology Model', code: 'phenology_model', match: [/infer/i, /model/i, /rice_inference/i] },
  { key: 'classify', label: '4. Classification', code: 'raster_classification', match: [/phenology/i] },
  { key: 'publish', label: '5. Auto-Publish', code: 'publish_wms', match: [/publish/i, /geoserver/i, /wms/i] },
];

function normalizeStatus(value?: string) {
  return String(value || '').toLowerCase();
}

function resolveStepStates(pipeline?: PipelineLike | null): Array<Omit<StepVisual, 'enabled' | 'loading'>> {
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
    return DISPLAY_STEPS.map((step, idx) => {
      if (done) return { key: step.key, label: step.label, code: step.code, state: 'completed' as const };
      if (!active) return { key: step.key, label: step.label, code: step.code, state: 'pending' as const };
      if (idx === 0) return { key: step.key, label: step.label, code: step.code, state: 'running' as const };
      return { key: step.key, label: step.label, code: step.code, state: 'pending' as const };
    });
  }

  return DISPLAY_STEPS.map((display) => {
    const matchedIdx = steps.findIndex((s) => display.match.some((re) => re.test(String(s?.name || ''))));
    const idx = matchedIdx >= 0 ? matchedIdx : Math.min(
      DISPLAY_STEPS.findIndex((d) => d.key === display.key),
      Math.max(steps.length - 1, 0),
    );
    const stepName = steps[idx]?.name || '';
    const st = normalizeStatus(results?.[stepName]?.status);

    if (st === 'completed' || st === 'success' || st === 'published' || (overall === 'completed' && idx <= currentIdx)) {
      return { key: display.key, label: display.label, code: display.code, state: 'completed' as const };
    }
    if (idx === currentIdx || st === 'running') {
      return { key: display.key, label: display.label, code: display.code, state: 'running' as const };
    }
    if (overall === 'completed') {
      return { key: display.key, label: display.label, code: display.code, state: 'completed' as const };
    }
    if (idx < currentIdx) {
      return { key: display.key, label: display.label, code: display.code, state: 'completed' as const };
    }
    return { key: display.key, label: display.label, code: display.code, state: 'pending' as const };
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
    if (pipeline && ['running', 'pending'].includes(normalizeStatus(pipeline.status))) {
      return pipeline;
    }
    const running = (recentPipelines || []).find((p) =>
      ['running', 'pending'].includes(normalizeStatus(p?.status)),
    );
    if (running) return running;
    return pipeline || recentPipelines?.[0] || null;
  }, [pipeline, recentPipelines]);

  const visuals = useMemo(() => {
    const base = resolveStepStates(activePipeline);
    const enableMap: Record<StepKey, boolean> = {
      ingest: !!step1Enabled,
      preprocess: !!step2Enabled,
      model: !!step3Enabled,
      classify: !!step4Enabled,
      publish: !!step5Enabled,
    };
    const loadingMap: Record<StepKey, boolean> = {
      ingest: !!step1Loading,
      preprocess: !!step2Loading,
      model: !!step3Loading,
      classify: !!step4Loading,
      publish: !!step5Loading,
    };
    return base.map((step) => ({
      ...step,
      enabled: canTriggerSteps && enableMap[step.key],
      loading: loadingMap[step.key],
    }));
  }, [
    activePipeline,
    canTriggerSteps,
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

  const handlers: Record<StepKey, (() => void) | undefined> = {
    ingest: onRunStep1,
    preprocess: onRunStep2,
    model: onRunStep3,
    classify: onRunStep4,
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
                <span className="rounded border border-blue-200 bg-blue-50 px-2 py-0.5 font-mono text-[11px] font-bold text-blue-700">
                  Run #{activePipeline.id}
                </span>
              ) : null}
            </div>
            <p className="mt-0.5 text-xs text-slate-500">
              {targetLabel ? `Target: ${targetLabel}` : 'Select schedule inputs, then run a step or full pipeline'}
              {' · '}
              {phenologyOptionalEnabled
                ? 'Phenology (Step 4) included in full pipeline'
                : 'Phenology (Step 4) optional — enable in schedule / Run Pipeline Now'}
              {' · '}
              Click any enabled step to review Job ID and confirm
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
            const running = step.state === 'running' || step.loading;
            const clickable = step.enabled && !step.loading && typeof handlers[step.key] === 'function';
            return (
              <button
                key={step.key}
                type="button"
                disabled={!clickable}
                onClick={() => handlers[step.key]?.()}
                title={
                  clickable
                    ? step.key === 'ingest' ||
                      step.key === 'preprocess' ||
                      step.key === 'model' ||
                      step.key === 'classify' ||
                      step.key === 'publish'
                      ? `Review ${step.label}`
                      : `Run ${step.label}`
                    : step.enabled
                      ? 'Step is busy'
                      : 'Complete prior inputs/steps to enable'
                }
                className={cn(
                  'flex flex-col items-center justify-center gap-1 rounded-lg border p-3 transition',
                  completed && 'border-emerald-300 bg-emerald-50 text-emerald-800',
                  running && 'border-2 border-blue-600 bg-blue-50 text-blue-800 shadow-md',
                  !completed && !running && 'border-slate-200 bg-slate-50 text-slate-500',
                  clickable && 'cursor-pointer hover:shadow',
                  !clickable && 'cursor-not-allowed opacity-80',
                )}
              >
                {completed ? (
                  <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                ) : running ? (
                  <Loader2 className="h-4 w-4 animate-spin text-blue-600" />
                ) : (
                  <Circle className="h-4 w-4 text-slate-300" />
                )}
                <span className="font-bold leading-snug text-slate-800">
                  {step.label}
                  {step.key === 'classify' ? (
                    <span className="ml-1 text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                      {phenologyOptionalEnabled ? '' : '(optional)'}
                    </span>
                  ) : null}
                </span>
                <span
                  className={cn(
                    'font-mono text-[10px] font-medium',
                    completed && 'text-emerald-600',
                    running && 'font-bold text-blue-600',
                    !completed && !running && 'text-slate-400',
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
