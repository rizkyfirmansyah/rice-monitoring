import React, { useEffect, useState } from 'react';
import { Globe2, Loader2, Play } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import PipelineJobIdSelect, {
  canConfirmWithJobId,
  type PipelineJobOption,
} from '@/components/PipelineJobIdSelect';
import { cn } from '@/lib/utils';

type DatasetCandidate = {
  relativePath: string;
  name?: string;
};

type Step5PublishConfirmModalProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  availableStep3JobIds?: PipelineJobOption[];
  selectedStep3JobId?: string | null;
  setSelectedStep3JobId?: (value: string | null) => void;
  hasPublishableInferenceTifs?: boolean;
  hasPublishablePhenologyTifs?: boolean;
  phenologyProcessingEnabled?: boolean;
  publishing?: boolean;
  onConfirmPublish: (args: { selectedDatasetPath: string; datasetSource: 'inference' | 'phenology' }) => void;
  loadDatasetCandidates: (source: 'inference' | 'phenology') => Promise<DatasetCandidate[]>;
};

export default function Step5PublishConfirmModal({
  open,
  onOpenChange,
  availableStep3JobIds = [],
  selectedStep3JobId = null,
  setSelectedStep3JobId,
  hasPublishableInferenceTifs = false,
  hasPublishablePhenologyTifs = false,
  phenologyProcessingEnabled = false,
  publishing = false,
  onConfirmPublish,
  loadDatasetCandidates,
}: Step5PublishConfirmModalProps) {
  const [datasetSource, setDatasetSource] = useState<'inference' | 'phenology'>('inference');
  const [candidates, setCandidates] = useState<DatasetCandidate[]>([]);
  const [selectedPath, setSelectedPath] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const needsStep3Job = datasetSource === 'inference';
  const canConfirmJob = canConfirmWithJobId(availableStep3JobIds, selectedStep3JobId, needsStep3Job);

  useEffect(() => {
    if (!open) return;
    const preferred: 'inference' | 'phenology' =
      phenologyProcessingEnabled && hasPublishablePhenologyTifs && !hasPublishableInferenceTifs
        ? 'phenology'
        : 'inference';
    setDatasetSource(preferred);
  }, [open, phenologyProcessingEnabled, hasPublishablePhenologyTifs, hasPublishableInferenceTifs]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    const run = async () => {
      setLoading(true);
      setError('');
      try {
        const list = await loadDatasetCandidates(datasetSource);
        if (cancelled) return;
        setCandidates(list);
        setSelectedPath((prev) =>
          prev && list.some((c) => c.relativePath === prev) ? prev : list[0]?.relativePath || '',
        );
      } catch (e: any) {
        if (!cancelled) {
          setError(e?.message || 'Failed to load publishable datasets.');
          setCandidates([]);
          setSelectedPath('');
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    void run();
    return () => {
      cancelled = true;
    };
  }, [open, datasetSource, loadDatasetCandidates]);

  const canPublish = canConfirmJob && !!selectedPath && !loading && !publishing;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl gap-0 overflow-hidden p-0 sm:rounded-xl">
        <DialogHeader className="space-y-0 border-b border-slate-100 px-6 pb-4 pt-6 text-left">
          <div className="flex items-start gap-3 pr-6">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-indigo-100 text-indigo-700">
              <Globe2 className="h-5 w-5" />
            </div>
            <div className="min-w-0 flex-1">
              <DialogTitle className="text-base font-bold text-slate-900">
                Step 5: Auto-Publish{' '}
                <span className="font-mono text-sm font-semibold text-slate-600">(`publish_wms`)</span>
              </DialogTitle>
              <DialogDescription className="mt-1 text-sm text-slate-500">
                Publish selected raster output to GeoServer / WMS
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        <div className="space-y-4 px-6 py-4">
          <div>
            <div className="mb-1.5 text-[11px] font-bold uppercase tracking-wide text-slate-500">
              Dataset source
            </div>
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                size="sm"
                variant={datasetSource === 'inference' ? 'default' : 'outline'}
                className={cn('h-8 text-xs', datasetSource === 'inference' && 'bg-blue-600 hover:bg-blue-700')}
                onClick={() => setDatasetSource('inference')}
              >
                Inference extent
              </Button>
              <Button
                type="button"
                size="sm"
                variant={datasetSource === 'phenology' ? 'default' : 'outline'}
                className={cn('h-8 text-xs', datasetSource === 'phenology' && 'bg-blue-600 hover:bg-blue-700')}
                disabled={!phenologyProcessingEnabled && !hasPublishablePhenologyTifs}
                onClick={() => setDatasetSource('phenology')}
              >
                Phenology stages
              </Button>
            </div>
          </div>

          {needsStep3Job ? (
            <PipelineJobIdSelect
              label="Step 3 Job / Pipeline ID"
              options={availableStep3JobIds}
              value={selectedStep3JobId}
              onChange={(v) => setSelectedStep3JobId?.(v)}
              helperText="Links publish to the rice-extent / inference run that produced the raster."
            />
          ) : null}

          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
            <div className="mb-2 text-[11px] font-bold uppercase tracking-wide text-slate-500">
              Dataset to publish
            </div>
            {loading ? (
              <div className="flex items-center gap-2 text-xs text-slate-500">
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading datasets…
              </div>
            ) : error ? (
              <p className="text-xs text-rose-600">{error}</p>
            ) : candidates.length === 0 ? (
              <p className="text-xs text-slate-500">No publishable GeoTIFF found for this source.</p>
            ) : (
              <div className="max-h-40 space-y-2 overflow-y-auto">
                {candidates.map((item) => (
                  <label
                    key={item.relativePath}
                    className="flex cursor-pointer items-start gap-2 rounded-md border border-slate-200 bg-white px-2.5 py-2 text-xs"
                  >
                    <input
                      type="radio"
                      className="mt-0.5"
                      checked={selectedPath === item.relativePath}
                      onChange={() => setSelectedPath(item.relativePath)}
                    />
                    <span className="min-w-0 break-all font-mono text-slate-700">
                      {item.relativePath}
                    </span>
                  </label>
                ))}
              </div>
            )}
          </div>
        </div>

        <DialogFooter className="gap-2 border-t border-slate-100 bg-slate-50/80 px-6 py-4 sm:justify-end">
          <Button type="button" variant="secondary" disabled={publishing} onClick={() => onOpenChange(false)}>
            Close
          </Button>
          <Button
            type="button"
            className="bg-blue-600 text-white hover:bg-blue-700"
            disabled={!canPublish}
            onClick={() => {
              onOpenChange(false);
              onConfirmPublish({ selectedDatasetPath: selectedPath, datasetSource });
            }}
          >
            {publishing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            {publishing ? 'Publishing…' : 'Confirm & Publish'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
