import React, { useMemo } from 'react';
import { CheckCircle2, Boxes, Loader2, Play } from 'lucide-react';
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

type PipelineRequestLike = {
  aoi?: string[];
  years?: string | number;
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

  const outputFilename = useMemo(() => {
    const slug =
      aoiNames.length === 0
        ? 'bali'
        : aoiNames.length > 1
          ? 'bali'
          : String(slugifyAoiNames(aoiNames[0]) || 'bali').toLowerCase();
    return `${slug}_class_xgb.tif`;
  }, [aoiNames]);

  const canConfirm = canConfirmWithJobId(availableStep2JobIds, selectedStep2JobId);
  const status = String(step3Status || '').toLowerCase();
  const statusCompleted = step3Completed || ['completed', 'success'].includes(status);
  const statusFailed = ['failed', 'error'].includes(status);
  const statusRunning = ['running', 'pending'].includes(status) || step3Loading;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl gap-0 overflow-hidden p-0 sm:rounded-xl">
        <DialogHeader className="space-y-0 border-b border-slate-100 px-6 pb-4 pt-6 text-left">
          <div className="flex items-start gap-3 pr-6">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-sky-100 text-sky-700">
              <Boxes className="h-5 w-5" />
            </div>
            <div className="min-w-0 flex-1">
              <DialogTitle className="text-base font-bold text-slate-900">
                Step 3: Classification{' '}
                <span className="font-mono text-sm font-semibold text-slate-600">(`rice_inference`)</span>
              </DialogTitle>
              <DialogDescription className="mt-1 text-sm text-slate-500">
                Rice extent inference from preprocessed SAR / optical features
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        <div className="space-y-4 px-6 py-4">
          <p className="text-sm text-slate-600">
            Runs time-series feature extraction and XGB inference to produce the rice extent classification
            raster for the selected AOI / year ({year}).
          </p>

          <PipelineJobIdSelect
            label="Step 2 Job / Pipeline ID"
            options={availableStep2JobIds}
            value={selectedStep2JobId}
            onChange={(v) => setSelectedStep2JobId?.(v)}
            helperText="Required when prior Step 2 preprocessing runs exist."
          />

          <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-950">
            <span className="font-bold text-amber-800">Outputs:</span> Rice extent classification{' '}
            <code className="rounded bg-white px-1.5 py-0.5 font-mono text-xs">{outputFilename}</code>
          </div>
        </div>

        <DialogFooter className="flex-col gap-3 border-t border-slate-100 bg-slate-50/80 px-6 py-4 sm:flex-row sm:items-center sm:justify-between">
          <div
            className={cn(
              'flex items-center gap-1.5 text-sm font-semibold',
              statusCompleted && 'text-emerald-700',
              statusFailed && 'text-rose-700',
              statusRunning && !statusFailed && 'text-blue-700',
              !statusCompleted && !statusFailed && !statusRunning && 'text-slate-500',
            )}
          >
            {statusCompleted ? (
              <CheckCircle2 className="h-4 w-4" />
            ) : statusRunning ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : null}
            Status:{' '}
            {statusCompleted
              ? 'Completed'
              : statusFailed
                ? 'Failed'
                : statusRunning
                  ? 'Running'
                  : status || 'Ready'}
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
              {step3Loading
                ? 'Starting…'
                : statusCompleted || statusFailed
                  ? 'Re-run Step 3'
                  : 'Confirm & Run Step 3'}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
