import React, { useState } from 'react';
import { Trash2, Loader2 } from 'lucide-react';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { API_BASE_URL } from './utils';

/**
 * Storage & Sanity Cleanup Policy — admin control for reclaiming Step 1–4
 * intermediates while keeping GeoServer WMS / PostGIS layers.
 */
export default function StorageCleanupPanel({
  autoCleanupEnabled,
  onAutoCleanupChange,
  onMessage,
}) {
  const [cleanupBusy, setCleanupBusy] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);

  const runCleanupNow = async () => {
    setCleanupBusy(true);
    try {
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.post(`${apiUrl}/api/data/cleanup-intermediates`, null, {
        timeout: 120000,
      });
      const data = resp.data || {};
      onMessage?.({
        type: 'success',
        text:
          data.message ||
          `Removed ${data.deleted_count ?? 0} path(s) under intermediary/ and results/. GeoServer WMS unchanged.`,
      });
    } catch (error) {
      const detail = error.response?.data?.detail || error.message;
      onMessage?.({
        type: 'error',
        text: `Intermediate cleanup failed: ${detail}`,
      });
    } finally {
      setCleanupBusy(false);
      setShowConfirm(false);
    }
  };

  return (
    <>
      <section id="group-storage-&-cleanup" className="scroll-mt-28 space-y-4">
        <h3 className="mb-4 flex items-center gap-2 border-b-2 border-slate-200 pb-2 text-base font-semibold text-blue-600">
          <Trash2 className="h-4 w-4 text-amber-600" aria-hidden />
          Storage &amp; Sanity Cleanup Policy
        </h3>

        <div className="rounded-md border border-slate-200 bg-[#f8f9fa] p-4 space-y-4">
          <label className="flex cursor-pointer items-start justify-between gap-4">
            <div className="min-w-0 flex-1">
              <p className="text-xs font-semibold text-slate-800">
                Auto-Delete Intermediate Satellite Imagery
              </p>
              <p className="mt-1 text-xs italic leading-relaxed text-slate-500">
                After a successful GeoServer publish, deletes only{' '}
                <code className="font-mono text-[10px]">intermediary/</code> and{' '}
                <code className="font-mono text-[10px]">results/</code>. Keeps{' '}
                <code className="font-mono text-[10px]">boundaries/</code>,{' '}
                <code className="font-mono text-[10px]">reference/</code> (incl. training),{' '}
                <code className="font-mono text-[10px]">logs/</code>, and live WMS services.
              </p>
            </div>
            <input
              type="checkbox"
              className="mt-0.5 h-4 w-4 shrink-0 rounded border-slate-300 accent-amber-500"
              checked={!!autoCleanupEnabled}
              onChange={(e) => onAutoCleanupChange?.(e.target.checked)}
              aria-label="Auto-delete intermediate satellite imagery after publish"
            />
          </label>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
            <p className="text-[11px] leading-relaxed text-slate-500">
              Manual purge removes{' '}
              <code className="rounded bg-slate-200 px-1 font-mono text-[10px]">intermediary/</code>{' '}
              and{' '}
              <code className="rounded bg-slate-200 px-1 font-mono text-[10px]">results/</code>{' '}
              now. Training samples stay under{' '}
              <code className="rounded bg-slate-200 px-1 font-mono text-[10px]">reference/training/</code>.
            </p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="shrink-0 border-amber-300 text-amber-800 hover:bg-amber-50"
              disabled={cleanupBusy}
              onClick={() => setShowConfirm(true)}
            >
              {cleanupBusy ? (
                <>
                  <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                  Cleaning…
                </>
              ) : (
                <>
                  <Trash2 className="mr-1.5 h-3.5 w-3.5" />
                  Clean up intermediates now
                </>
              )}
            </Button>
          </div>
        </div>
      </section>

      <Dialog open={showConfirm} onOpenChange={(open) => !cleanupBusy && setShowConfirm(open)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Delete intermediary/ and results/?</DialogTitle>
            <DialogDescription>
              This permanently removes <code>intermediary/</code> and <code>results/</code> only.
              GeoServer WMS / PostGIS layers stay intact. Boundaries, reference assets (including
              training samples), and logs are preserved.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2 sm:gap-0">
            <Button
              variant="outline"
              onClick={() => setShowConfirm(false)}
              disabled={cleanupBusy}
            >
              Cancel
            </Button>
            <Button
              className="bg-amber-600 text-white hover:bg-amber-500"
              onClick={runCleanupNow}
              disabled={cleanupBusy}
            >
              {cleanupBusy ? 'Cleaning…' : 'Confirm cleanup'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
