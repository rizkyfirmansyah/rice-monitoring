import React, { useEffect, useMemo, useState } from 'react';
import { CheckCircle2, CloudDownload, Loader2, Play, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { CheckboxField } from '@/components/ui/checkbox-field';
import { formatMonths } from '@/components/ConfigManager/utils';
import { cn } from '@/lib/utils';

type PipelineRequestLike = {
  aoi?: string[];
  years?: string | number;
  months?: number[];
  collection?: string[] | string;
  s2_l2a_ndvi_enabled?: boolean;
  phenology_processing_enabled?: boolean;
};

type Step1IngestConfirmModalProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  pipelineRequest: PipelineRequestLike;
  setPipelineRequest?: (updater: (prev: any) => any) => void;
  variables?: Record<string, string | number | boolean | null | undefined>;
  apiBaseUrl?: string;
  step1Loading?: boolean;
  pipelineLoading?: boolean;
  step1Status?: string | null;
  onRunIndividually: () => void;
  onRunPipeline: () => void;
};

const FUSION_PILLS: Record<string, string[]> = {
  s1_hls: ['Sentinel-1 (S1)', 'HLS Sentinel-30 (HLSS30)', 'HLS Landsat-30 (HLSL30)'],
  s1_hls_s2: [
    'Sentinel-1 (S1)',
    'HLS Sentinel-30 (HLSS30)',
    'HLS Landsat-30 (HLSL30)',
    'Sentinel-2 L2A (S2) BOA',
  ],
};

const DEFAULT_BOUNDS_FLAT = [114.431628, -8.849259, 115.712436, -8.061622];

function normalizeCollection(raw: unknown): string[] {
  if (Array.isArray(raw)) return raw.map((c) => String(c).trim()).filter(Boolean);
  if (typeof raw === 'string' && raw.trim()) return [raw.trim()];
  return [];
}

function resolveFusionKey(collection: string[], s2Enabled?: boolean): keyof typeof FUSION_PILLS {
  const hasS2 = s2Enabled === true || collection.some((c) => c.toLowerCase() === 's2');
  return hasS2 ? 's1_hls_s2' : 's1_hls';
}

function parseWorkerCount(
  variables: Step1IngestConfirmModalProps['variables'],
  key: string,
  fallback: number,
): number {
  const raw = variables?.[key];
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : fallback;
}

function flattenBbox(bbox: unknown): number[] | null {
  if (!Array.isArray(bbox)) return null;
  if (bbox.length === 4 && bbox.every((v) => typeof v === 'number')) {
    return bbox as number[];
  }
  if (
    bbox.length === 2 &&
    Array.isArray(bbox[0]) &&
    Array.isArray(bbox[1]) &&
    bbox[0].length >= 2 &&
    bbox[1].length >= 2
  ) {
    const x0 = Number(bbox[0][0]);
    const y0 = Number(bbox[0][1]);
    const x1 = Number(bbox[1][0]);
    const y1 = Number(bbox[1][1]);
    if (![x0, y0, x1, y1].every(Number.isFinite)) return null;
    return [Math.min(x0, x1), Math.min(y0, y1), Math.max(x0, x1), Math.max(y0, y1)];
  }
  return null;
}

function formatBbox(values: number[]): string {
  return `[${values.map((v) => (Math.abs(v) >= 100 ? v.toFixed(2) : v.toFixed(2))).join(', ')}]`;
}

export default function Step1IngestConfirmModal({
  open,
  onOpenChange,
  pipelineRequest,
  setPipelineRequest,
  variables = {},
  apiBaseUrl = '',
  step1Loading = false,
  pipelineLoading = false,
  step1Status = null,
  onRunIndividually,
  onRunPipeline,
}: Step1IngestConfirmModalProps) {
  const [bboxLoading, setBboxLoading] = useState(false);
  const [bboxFlat, setBboxFlat] = useState<number[] | null>(null);

  const aoiNames = useMemo(
    () => (Array.isArray(pipelineRequest.aoi) ? pipelineRequest.aoi.filter(Boolean).map(String) : []),
    [pipelineRequest.aoi],
  );

  const year = String(pipelineRequest.years || new Date().getFullYear()).trim();
  const monthsLabel = formatMonths(pipelineRequest.months) || '—';

  const collection = useMemo(
    () => normalizeCollection(pipelineRequest.collection),
    [pipelineRequest.collection],
  );
  const fusionKey = resolveFusionKey(collection, pipelineRequest.s2_l2a_ndvi_enabled);
  const satellitePills = FUSION_PILLS[fusionKey];

  const s1Workers = parseWorkerCount(variables, 'S1_DOWNLOAD_WORKERS', 4);
  const s2Workers = parseWorkerCount(variables, 'S2_DOWNLOAD_WORKERS', 4);

  const status = String(step1Status || '').toLowerCase();
  const statusCompleted = ['completed', 'success'].includes(status);
  const statusRunning = ['running', 'pending'].includes(status) || step1Loading;
  const busy = step1Loading || pipelineLoading;

  useEffect(() => {
    if (!open) return;
    let cancelled = false;

    const loadBbox = async () => {
      if (aoiNames.length === 0) {
        setBboxFlat(DEFAULT_BOUNDS_FLAT);
        return;
      }
      setBboxLoading(true);
      try {
        const districtsParam = encodeURIComponent(aoiNames.join(','));
        const resp = await fetch(`${apiBaseUrl}/api/districts?districts=${districtsParam}`);
        if (!resp.ok) throw new Error(`bbox ${resp.status}`);
        const data = await resp.json();
        const flat = flattenBbox(data?.bbox);
        if (!cancelled) setBboxFlat(flat || DEFAULT_BOUNDS_FLAT);
      } catch {
        if (!cancelled) setBboxFlat(DEFAULT_BOUNDS_FLAT);
      } finally {
        if (!cancelled) setBboxLoading(false);
      }
    };

    void loadBbox();
    return () => {
      cancelled = true;
    };
  }, [open, aoiNames, apiBaseUrl]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl gap-0 overflow-hidden p-0 sm:rounded-xl">
        <DialogHeader className="space-y-0 border-b border-slate-100 px-6 pb-4 pt-6 text-left">
          <div className="flex items-start gap-3 pr-6">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-emerald-100 text-emerald-700">
              <CloudDownload className="h-5 w-5" />
            </div>
            <div className="min-w-0 flex-1">
              <DialogTitle className="text-base font-bold text-slate-900">
                Step 1: Data Ingestion{' '}
                <span className="font-mono text-sm font-semibold text-slate-600">(`sentinel_download`)</span>
              </DialogTitle>
              <DialogDescription className="mt-1 text-sm text-slate-500">
                Query Copernicus Data Space Ecosystem (CDSE) APIs
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        <div className="space-y-4 px-6 py-4">
          <p className="text-sm text-slate-600">
            Queries CDSE Sentinel-1 SAR &amp; Sentinel-2 / HLS Optical endpoints for the selected AOI and
            year/month window. Confirm whether to run this step alone or start the full sequential pipeline.
          </p>

          <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <div className="text-[11px] font-bold uppercase tracking-wide text-slate-500">Target AOI</div>
                <div className="mt-1 text-sm font-semibold text-slate-900">
                  {aoiNames.length > 0 ? aoiNames.join(', ') : '—'}
                </div>
                <div className="mt-1 font-mono text-xs text-slate-500">
                  {bboxLoading ? 'Resolving bbox…' : formatBbox(bboxFlat || DEFAULT_BOUNDS_FLAT)}
                </div>
              </div>

              <div>
                <div className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
                  Date Window (Year &amp; Months)
                </div>
                <div className="mt-1 text-sm font-semibold text-slate-900">
                  {year}
                  <span className="mx-1.5 font-normal text-slate-400">·</span>
                  {monthsLabel}
                </div>
              </div>

              <div className="sm:col-span-2">
                <div className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
                  Satellite Data
                </div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {satellitePills.map((pill) => (
                    <span
                      key={pill}
                      className="rounded-md border border-sky-200 bg-sky-50 px-2 py-0.5 text-xs font-medium text-sky-800"
                    >
                      {pill}
                    </span>
                  ))}
                </div>
              </div>

              <div className="sm:col-span-2">
                <div className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
                  Worker Threads
                </div>
                <div className="mt-2 flex flex-wrap gap-2">
                  <span className="rounded-md border border-slate-200 bg-white px-2.5 py-1 font-mono text-xs text-slate-700">
                    {s1Workers} Workers <span className="text-slate-400">(S1_DOWNLOAD_WORKERS)</span>
                  </span>
                  <span className="rounded-md border border-slate-200 bg-white px-2.5 py-1 font-mono text-xs text-slate-700">
                    {s2Workers} Workers <span className="text-slate-400">(S2_DOWNLOAD_WORKERS)</span>
                  </span>
                </div>
              </div>
            </div>
          </div>

          <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-950">
            <span className="font-bold">Outputs:</span> Raw <code className="rounded bg-white px-1.5 py-0.5 text-xs">.SAFE</code>{' '}
            / <code className="rounded bg-white px-1.5 py-0.5 text-xs">.zip</code> products and HLS tiles under{' '}
            <code className="rounded bg-white px-1.5 py-0.5 font-mono text-xs">/app/data/</code>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="mb-2 text-[11px] font-bold uppercase tracking-wide text-slate-500">
              Full pipeline options
            </div>
            <CheckboxField
              id="step1-include-phenology"
              checked={!!pipelineRequest.phenology_processing_enabled}
              disabled={!setPipelineRequest}
              label={
                <span>
                  <span className="font-semibold text-slate-800">Include phenology (optional Step 4)</span>
                  <span className="mt-0.5 block text-xs font-normal text-slate-500">
                    When on: 1 → 2 → 3 (classification) → 4 (phenology) → publish. When off: 1 → 2 → 3 → publish.
                  </span>
                </span>
              }
              onChange={(checked) =>
                setPipelineRequest?.((prev) => ({
                  ...prev,
                  phenology_processing_enabled: checked,
                }))
              }
            />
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
            <Button type="button" variant="secondary" disabled={busy} onClick={() => onOpenChange(false)}>
              Close
            </Button>
            <Button
              type="button"
              variant="outline"
              className="border-blue-300 text-blue-700 hover:bg-blue-50"
              disabled={busy || aoiNames.length === 0}
              onClick={() => {
                onOpenChange(false);
                onRunIndividually();
              }}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              {step1Loading ? 'Starting…' : 'Run Individually'}
            </Button>
            <Button
              type="button"
              className="bg-blue-600 text-white hover:bg-blue-700"
              disabled={busy || aoiNames.length === 0}
              onClick={() => {
                onOpenChange(false);
                onRunPipeline();
              }}
            >
              <Play className="h-3.5 w-3.5" />
              {pipelineLoading ? 'Starting…' : 'Run Pipeline Now'}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
