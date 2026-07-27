import React, { useMemo } from 'react';
import { CheckCircle2, Leaf, Loader2, Play } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Badge } from '@/components/ui/badge';
import { slugifyAoiNames } from '@/components/ConfigManager/utils';
import PipelineJobIdSelect, {
  canConfirmWithJobId,
  type PipelineJobOption,
} from '@/components/PipelineJobIdSelect';
import { cn } from '@/lib/utils';

const DEFAULT_FLOODED = {
  flooded_ndvi_last_max: 0.4,
  flooded_lswi_last_min: 0.1,
  flooded_vh_last_max: -15.0,
};

type Step4ClassificationConfirmModalProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  pipelineRequest: {
    aoi?: string[];
    years?: string | number;
    phenology_thresholds?: Record<string, number | string>;
    phenology_processing_enabled?: boolean;
  };
  availableStep3JobIds?: PipelineJobOption[];
  selectedStep3JobId?: string | null;
  setSelectedStep3JobId?: (value: string | null) => void;
  step4Loading?: boolean;
  step4Status?: string | null;
  step4Completed?: boolean;
  onConfirmRun: () => void;
};

function toNum(value: unknown, fallback: number): number {
  const n = Number(value);
  return Number.isFinite(n) ? n : fallback;
}

export default function Step4ClassificationConfirmModal({
  open,
  onOpenChange,
  pipelineRequest,
  availableStep3JobIds = [],
  selectedStep3JobId = null,
  setSelectedStep3JobId,
  step4Loading = false,
  step4Status = null,
  step4Completed = false,
  onConfirmRun,
}: Step4ClassificationConfirmModalProps) {
  const year = String(pipelineRequest.years || new Date().getFullYear()).trim();
  const aoiNames = useMemo(
    () => (Array.isArray(pipelineRequest.aoi) ? pipelineRequest.aoi.filter(Boolean).map(String) : []),
    [pipelineRequest.aoi],
  );
  const thresholds = useMemo(() => {
    const raw = pipelineRequest.phenology_thresholds || {};
    return {
      flooded_ndvi_last_max: toNum(raw.flooded_ndvi_last_max, DEFAULT_FLOODED.flooded_ndvi_last_max),
      flooded_lswi_last_min: toNum(raw.flooded_lswi_last_min, DEFAULT_FLOODED.flooded_lswi_last_min),
      flooded_vh_last_max: toNum(raw.flooded_vh_last_max, DEFAULT_FLOODED.flooded_vh_last_max),
    };
  }, [pipelineRequest.phenology_thresholds]);

  const outputFilename = useMemo(() => {
    const slug =
      aoiNames.length !== 1
        ? 'bali'
        : String(slugifyAoiNames(aoiNames[0]) || 'bali').toLowerCase();
    return `${slug}_phenology_s1s2_30d_${year}.tif`;
  }, [aoiNames, year]);

  const canConfirm = canConfirmWithJobId(availableStep3JobIds, selectedStep3JobId);
  const status = String(step4Status || '').toLowerCase();
  const statusCompleted = step4Completed || ['completed', 'success'].includes(status);
  const statusFailed = ['failed', 'error'].includes(status);
  const statusRunning = (['running', 'pending'].includes(status) || step4Loading) && !statusFailed;
  const phenologyOn = !!pipelineRequest.phenology_processing_enabled;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl gap-0 overflow-hidden p-0 sm:rounded-xl">
        <DialogHeader className="space-y-0 border-b border-slate-100 px-6 pb-4 pt-6 text-left">
          <div className="flex items-start gap-3 pr-6">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-emerald-100 text-emerald-700">
              <Leaf className="h-5 w-5" />
            </div>
            <div className="min-w-0 flex-1">
              <DialogTitle className="text-base font-bold text-slate-900">
                Step 4: Phenology{' '}
                <span className="rounded-md border border-slate-200 bg-slate-100 px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-slate-500">
                  Optional
                </span>{' '}
                <span className="font-mono text-sm font-semibold text-slate-600">(`phenology_classification`)</span>
              </DialogTitle>
              <DialogDescription className="mt-1 text-sm text-slate-500">
                Vegetation index evaluation (NDVI, LSWI, VH/VV) — skipped when phenology is off
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        <div className="space-y-4 px-6 py-4">
          <p className="text-sm text-slate-600">
            Evaluates crop growth stages across time-series stacks using calibrated rule-based thresholds.
            This step is optional in Run Pipeline Now.
          </p>

          <div className="flex flex-wrap items-center gap-2">
            <Badge
              variant="outline"
              className={
                phenologyOn
                  ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                  : 'border-slate-200 bg-slate-100 text-slate-600'
              }
            >
              {phenologyOn ? 'Included in pipeline' : 'Currently skipped'}
            </Badge>
            {!phenologyOn ? (
              <span className="text-xs text-amber-700">
                Enable “Include phenology” on the schedule card / Run Pipeline Now to run this step.
              </span>
            ) : null}
          </div>

          <PipelineJobIdSelect
            label="Step 3 Job / Pipeline ID"
            options={availableStep3JobIds}
            value={selectedStep3JobId}
            onChange={(v) => setSelectedStep3JobId?.(v)}
            helperText="Required when prior Step 3 (rice extent / inference) runs exist."
          />

          <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
              <div>
                <div className="text-[11px] font-bold uppercase tracking-wide text-slate-500">NDVI Last Max</div>
                <div className="mt-1 font-mono text-sm font-semibold text-slate-900">
                  {thresholds.flooded_ndvi_last_max.toFixed(2)}
                </div>
              </div>
              <div>
                <div className="text-[11px] font-bold uppercase tracking-wide text-slate-500">LSWI Last Min</div>
                <div className="mt-1 font-mono text-sm font-semibold text-slate-900">
                  {thresholds.flooded_lswi_last_min.toFixed(2)}
                </div>
              </div>
              <div>
                <div className="text-[11px] font-bold uppercase tracking-wide text-slate-500">VH Last Max</div>
                <div className="mt-1 font-mono text-sm font-semibold text-slate-900">
                  {thresholds.flooded_vh_last_max.toFixed(1)} dB
                </div>
              </div>
            </div>
          </div>

          <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-950">
            <span className="font-bold text-amber-800">Outputs:</span> Phenology stage raster{' '}
            <code className="rounded bg-white px-1.5 py-0.5 font-mono text-xs">{outputFilename}</code>
          </div>
        </div>

        <DialogFooter className="flex-col gap-3 border-t border-slate-100 bg-slate-50/80 px-6 py-4 sm:flex-row sm:items-center sm:justify-between">
          <div
            className={cn(
              'flex items-center gap-1.5 text-sm font-semibold',
              statusCompleted && 'text-emerald-700',
              statusFailed && 'text-rose-700',
              statusRunning && 'text-blue-700',
              !statusCompleted && !statusFailed && !statusRunning && 'text-slate-500',
            )}
          >
            {statusCompleted ? <CheckCircle2 className="h-4 w-4" /> : null}
            {statusRunning ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
            Status:{' '}
            {statusCompleted
              ? 'Completed'
              : statusFailed
                ? 'Failed'
                : statusRunning
                  ? 'Running'
                  : status || 'Ready'}
          </div>
          <div className="flex flex-col-reverse gap-2 sm:flex-row">
            <Button type="button" variant="secondary" disabled={step4Loading} onClick={() => onOpenChange(false)}>
              Close
            </Button>
            <Button
              type="button"
              className="bg-blue-600 text-white hover:bg-blue-700"
              disabled={step4Loading || !canConfirm || !phenologyOn}
              onClick={() => {
                onOpenChange(false);
                onConfirmRun();
              }}
            >
              {step4Loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
              {step4Loading
                ? 'Starting…'
                : statusCompleted || statusFailed
                  ? 'Re-run Step 4'
                  : 'Confirm & Run Step 4'}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
