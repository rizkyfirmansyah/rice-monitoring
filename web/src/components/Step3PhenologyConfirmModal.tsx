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
import { slugifyAoiNames } from '@/components/ConfigManager/utils';
import PipelineJobIdSelect, {
  canConfirmWithJobId,
  type PipelineJobOption,
} from '@/components/PipelineJobIdSelect';
import { cn } from '@/lib/utils';

const DEFAULT_FLOODED_THRESHOLDS = {
  flooded_ndvi_last_max: 0.4,
  flooded_lswi_last_min: 0.1,
  flooded_vh_last_max: -15.0,
};

type PhenologyThresholds = {
  flooded_ndvi_last_max?: number | string;
  flooded_lswi_last_min?: number | string;
  flooded_vh_last_max?: number | string;
  [key: string]: number | string | undefined;
};

type PipelineRequestLike = {
  aoi?: string[];
  years?: string | number;
  phenology_thresholds?: PhenologyThresholds;
  phenology_processing_enabled?: boolean;
};

type Step3PhenologyConfirmModalProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  pipelineRequest: PipelineRequestLike;
  availableStep2JobIds?: PipelineJobOption[];
  selectedStep2JobId?: string | null;
  setSelectedStep2JobId?: (value: string | null) => void;
  step3Loading?: boolean;
  step3Status?: string | null;
  step3Completed?: boolean;
  onConfirmRun: () => void;
};

function toNum(value: unknown, fallback: number): number {
  const n = Number(value);
  return Number.isFinite(n) ? n : fallback;
}

function formatThreshold(value: number, digits = 2): string {
  return value.toFixed(digits);
}

export default function Step3PhenologyConfirmModal({
  open,
  onOpenChange,
  pipelineRequest,
  availableStep2JobIds = [],
  selectedStep2JobId = null,
  setSelectedStep2JobId,
  step3Loading = false,
  step3Status = null,
  step3Completed = false,
  onConfirmRun,
}: Step3PhenologyConfirmModalProps) {
  const year = String(pipelineRequest.years || new Date().getFullYear()).trim();
  const aoiNames = useMemo(
    () => (Array.isArray(pipelineRequest.aoi) ? pipelineRequest.aoi.filter(Boolean).map(String) : []),
    [pipelineRequest.aoi],
  );

  const thresholds = useMemo(() => {
    const raw = pipelineRequest.phenology_thresholds || {};
    return {
      flooded_ndvi_last_max: toNum(raw.flooded_ndvi_last_max, DEFAULT_FLOODED_THRESHOLDS.flooded_ndvi_last_max),
      flooded_lswi_last_min: toNum(raw.flooded_lswi_last_min, DEFAULT_FLOODED_THRESHOLDS.flooded_lswi_last_min),
      flooded_vh_last_max: toNum(raw.flooded_vh_last_max, DEFAULT_FLOODED_THRESHOLDS.flooded_vh_last_max),
    };
  }, [pipelineRequest.phenology_thresholds]);

  const outputFilename = useMemo(() => {
    const slug =
      aoiNames.length === 0
        ? 'bali'
        : aoiNames.length > 1
          ? 'bali'
          : String(slugifyAoiNames(aoiNames[0]) || 'bali').toLowerCase();
    return `phenology_${slug}_${year}.tif`;
  }, [aoiNames, year]);

  const canConfirm = canConfirmWithJobId(availableStep2JobIds, selectedStep2JobId);
  const status = String(step3Status || '').toLowerCase();
  const statusCompleted = step3Completed || ['completed', 'success'].includes(status);
  const statusRunning = ['running', 'pending'].includes(status) || step3Loading;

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
                Step 3: Phenology Model Calibration{' '}
                <span className="font-mono text-sm font-semibold text-slate-600">(`phenology_model`)</span>
              </DialogTitle>
              <DialogDescription className="mt-1 text-sm text-slate-500">
                Vegetation Index Evaluation (NDVI, LSWI, VH/VV ratios)
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        <div className="space-y-4 px-6 py-4">
          <p className="text-sm text-slate-600">
            Evaluates crop growth stages across time-series stacks using calibrated rule-based thresholds.
          </p>

          <PipelineJobIdSelect
            label="Step 2 Job / Pipeline ID"
            options={availableStep2JobIds}
            value={selectedStep2JobId}
            onChange={(v) => setSelectedStep2JobId?.(v)}
            helperText="Required when prior Step 2 preprocessing runs exist."
          />

          <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
              <div>
                <div className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
                  NDVI Last Max
                </div>
                <div className="mt-1 font-mono text-sm font-semibold text-slate-900">
                  {formatThreshold(thresholds.flooded_ndvi_last_max)}
                </div>
              </div>
              <div>
                <div className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
                  LSWI Last Min
                </div>
                <div className="mt-1 font-mono text-sm font-semibold text-slate-900">
                  {formatThreshold(thresholds.flooded_lswi_last_min)}
                </div>
              </div>
              <div>
                <div className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
                  VH Last Max
                </div>
                <div className="mt-1 font-mono text-sm font-semibold text-slate-900">
                  {formatThreshold(thresholds.flooded_vh_last_max, 1)} dB
                </div>
              </div>
            </div>
            <p className="mt-3 text-xs text-slate-500">
              Flooded-stage defaults from Phenology Rule Calibration
              {pipelineRequest.phenology_processing_enabled ? '' : ' (phenology processing currently off)'}.
            </p>
          </div>

          <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-950">
            <span className="font-bold text-amber-800">Outputs:</span> Multi-layer phenology index array{' '}
            <code className="rounded bg-white px-1.5 py-0.5 font-mono text-xs">{outputFilename}</code>.
          </div>
        </div>

        <DialogFooter className="flex-col gap-3 border-t border-slate-100 bg-slate-50/80 px-6 py-4 sm:flex-row sm:items-center sm:justify-between">
          <div
            className={cn(
              'flex items-center gap-1.5 text-sm font-semibold',
              statusCompleted && 'text-emerald-700',
              statusRunning && 'text-blue-700',
              !statusCompleted && !statusRunning && 'text-slate-500',
            )}
          >
            {statusCompleted ? (
              <CheckCircle2 className="h-4 w-4" />
            ) : statusRunning ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : null}
            Status:{' '}
            {statusCompleted ? 'Completed' : statusRunning ? 'Running' : status ? status : 'Ready'}
          </div>
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <Button type="button" variant="secondary" disabled={step3Loading} onClick={() => onOpenChange(false)}>
              Close
            </Button>
            <Button
              type="button"
              className="bg-blue-600 text-white hover:bg-blue-700"
              disabled={step3Loading || !canConfirm}
              onClick={() => {
                onOpenChange(false);
                onConfirmRun();
              }}
            >
              {step3Loading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              {step3Loading ? 'Starting…' : statusCompleted ? 'Re-run Step 3' : 'Confirm & Run Step 3'}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
