import React, { useEffect, useMemo, useRef, useState } from 'react';
import type { MapViewState } from '@deck.gl/core';
import { WebMercatorViewport } from '@deck.gl/core';
import { Check, Download, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { cn } from '@/lib/utils';

export type DownloadExtentMode = 'view' | 'full';
export type DownloadCrs = 'EPSG:4326' | 'EPSG:32750';
export type DownloadDrawerState = 'form' | 'preparing' | 'ready';

type ReadyFile = {
  filename: string;
  blobUrl: string;
  sizeBytes: number;
  crs: DownloadCrs;
};

type LayerDownloadDrawerProps = {
  open: boolean;
  onClose: () => void;
  selectedLayers: string[];
  onRemoveLayer: (layerId: string) => void;
  viewState: MapViewState;
  mapWidth: number;
  mapHeight: number;
  wfsBaseUrl: string;
  layerShortName: (qualified: string) => string;
};

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function triggerBlobDownload(blobUrl: string, filename: string) {
  const a = document.createElement('a');
  a.href = blobUrl;
  a.download = filename;
  a.rel = 'noopener';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

function buildWfsShapeZipUrl(opts: {
  wfsBaseUrl: string;
  typeName: string;
  crs: DownloadCrs;
  bbox?: [number, number, number, number] | null;
}): string {
  const params = new URLSearchParams({
    SERVICE: 'WFS',
    VERSION: '1.0.0',
    REQUEST: 'GetFeature',
    TYPENAME: opts.typeName,
    OUTPUTFORMAT: 'SHAPE-ZIP',
    SRSNAME: opts.crs,
  });
  if (opts.bbox) {
    const [minx, miny, maxx, maxy] = opts.bbox;
    params.set('BBOX', `${minx},${miny},${maxx},${maxy}`);
  }
  return `${opts.wfsBaseUrl}?${params.toString()}`;
}

export function LayerDownloadDrawer({
  open,
  onClose,
  selectedLayers,
  onRemoveLayer,
  viewState,
  mapWidth,
  mapHeight,
  wfsBaseUrl,
  layerShortName,
}: LayerDownloadDrawerProps) {
  const [drawerState, setDrawerState] = useState<DownloadDrawerState>('form');
  const [extentMode, setExtentMode] = useState<DownloadExtentMode>('view');
  const [crs, setCrs] = useState<DownloadCrs>('EPSG:4326');
  const [progressPct, setProgressPct] = useState(0);
  const [progressText, setProgressText] = useState('Querying WFS features…');
  const [error, setError] = useState('');
  const [readyFiles, setReadyFiles] = useState<ReadyFile[]>([]);
  const abortRef = useRef<AbortController | null>(null);
  const blobUrlsRef = useRef<string[]>([]);

  const revokeBlobs = () => {
    for (const url of blobUrlsRef.current) {
      URL.revokeObjectURL(url);
    }
    blobUrlsRef.current = [];
  };

  useEffect(() => {
    if (!open) {
      abortRef.current?.abort();
      abortRef.current = null;
      revokeBlobs();
      setReadyFiles([]);
      setDrawerState('form');
      setError('');
      setProgressPct(0);
      setProgressText('Querying WFS features…');
    }
  }, [open]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      revokeBlobs();
    };
  }, []);

  const viewBboxLabel = useMemo(() => {
    try {
      const viewport = new WebMercatorViewport({
        ...viewState,
        width: Math.max(1, mapWidth),
        height: Math.max(1, mapHeight),
      });
      const [minx, miny, maxx, maxy] = viewport.getBounds();
      return `${minx.toFixed(4)}, ${miny.toFixed(4)} → ${maxx.toFixed(4)}, ${maxy.toFixed(4)}`;
    } catch {
      return 'Current viewport';
    }
  }, [viewState, mapWidth, mapHeight]);

  const resetToForm = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    revokeBlobs();
    setReadyFiles([]);
    setDrawerState('form');
    setError('');
    setProgressPct(0);
    setProgressText('Querying WFS features…');
  };

  const handleClose = () => {
    abortRef.current?.abort();
    onClose();
  };

  const prepareExport = async () => {
    if (selectedLayers.length === 0) return;

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    revokeBlobs();
    setReadyFiles([]);
    setError('');
    setDrawerState('preparing');
    setProgressPct(8);
    setProgressText('Querying WFS features…');

    let bbox: [number, number, number, number] | null = null;
    if (extentMode === 'view') {
      const viewport = new WebMercatorViewport({
        ...viewState,
        width: Math.max(1, mapWidth),
        height: Math.max(1, mapHeight),
      });
      const bounds = viewport.getBounds();
      bbox = [bounds[0], bounds[1], bounds[2], bounds[3]];
    }

    const collected: ReadyFile[] = [];
    const total = selectedLayers.length;

    try {
      for (let i = 0; i < total; i++) {
        const typeName = selectedLayers[i];
        const short = layerShortName(typeName);
        const filename = `${short}.zip`;
        const basePct = Math.round((i / total) * 85);
        setProgressPct(basePct + 10);
        setProgressText(
          total > 1
            ? `Exporting ${short} (${i + 1}/${total})…`
            : extentMode === 'view'
              ? 'Clipping to current view…'
              : 'Querying WFS features…',
        );

        const url = buildWfsShapeZipUrl({ wfsBaseUrl, typeName, crs, bbox });
        const resp = await fetch(url, { signal: controller.signal, mode: 'cors' });
        if (!resp.ok) {
          const detail = await resp.text().catch(() => '');
          throw new Error(detail?.slice(0, 240) || `WFS export failed (HTTP ${resp.status})`);
        }

        setProgressPct(basePct + 55);
        setProgressText(total > 1 ? `Receiving ${short}…` : 'Receiving shapefile…');

        const blob = await resp.blob();
        const contentType = (resp.headers.get('content-type') || '').toLowerCase();
        const looksLikeError =
          contentType.includes('xml') ||
          contentType.includes('html') ||
          contentType.includes('json') ||
          contentType.includes('text/plain');
        if (looksLikeError) {
          const text = await blob.text();
          throw new Error(text.slice(0, 240) || 'GeoServer returned an error instead of a shapefile ZIP');
        }
        // ZIP local file header signature is PK\x03\x04
        const header = new Uint8Array(await blob.slice(0, 4).arrayBuffer());
        const isZip =
          header.length >= 2 && header[0] === 0x50 && header[1] === 0x4b;
        if (!isZip) {
          const text = await blob.text();
          throw new Error(
            text.slice(0, 240) || 'Response was not a shapefile ZIP. Check that the layer supports WFS.',
          );
        }

        const blobUrl = URL.createObjectURL(blob);
        blobUrlsRef.current.push(blobUrl);
        const file: ReadyFile = {
          filename,
          blobUrl,
          sizeBytes: blob.size,
          crs,
        };
        collected.push(file);
        triggerBlobDownload(blobUrl, filename);
      }

      if (controller.signal.aborted) return;

      setProgressPct(100);
      setProgressText('Zipping bundle…');
      setReadyFiles(collected);
      setTimeout(() => {
        if (!controller.signal.aborted) setDrawerState('ready');
      }, 200);
    } catch (e: unknown) {
      if (e instanceof DOMException && e.name === 'AbortError') return;
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg || 'Export failed');
      setDrawerState('form');
      setProgressPct(0);
    }
  };

  if (!open) return null;

  const primaryFile = readyFiles[readyFiles.length - 1];

  return (
    <div
      className={cn(
        'absolute bottom-3 right-3 top-3 z-20 flex w-[min(100%-1.5rem,360px)] flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl',
      )}
      role="dialog"
      aria-label="Download layer"
    >
      {drawerState === 'form' ? (
        <>
          <div className="flex items-start justify-between gap-3 border-b border-slate-100 px-4 pb-3 pt-4">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">Download layer</h3>
              <p className="mt-0.5 text-xs leading-snug text-slate-500">
                Export selected layer(s) to shapefile for offline processing.
              </p>
            </div>
            <button
              type="button"
              className="rounded p-1 text-slate-400 hover:bg-slate-50 hover:text-slate-600"
              onClick={handleClose}
              aria-label="Close download drawer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="flex-1 space-y-4 overflow-y-auto px-4 py-3">
            {error ? (
              <p className="rounded-md border border-red-200 bg-red-50 px-2.5 py-2 text-[11px] text-red-700">
                {error}
              </p>
            ) : null}

            <section>
              <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Selected ({selectedLayers.length})
              </p>
              {selectedLayers.length === 0 ? (
                <p className="text-xs text-slate-400">No layers selected. Enable layers in the sidebar.</p>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {selectedLayers.map((id) => (
                    <span
                      key={id}
                      className="inline-flex max-w-full items-center gap-1.5 rounded-md bg-blue-50 px-2 py-1 font-mono text-[11px] font-semibold text-blue-700"
                    >
                      <span className="truncate">{layerShortName(id)}</span>
                      <button
                        type="button"
                        className="shrink-0 text-blue-600 hover:text-blue-900"
                        onClick={() => onRemoveLayer(id)}
                        aria-label={`Remove ${layerShortName(id)}`}
                      >
                        ×
                      </button>
                    </span>
                  ))}
                </div>
              )}
            </section>

            <section>
              <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500">Format</p>
              <div className="rounded-lg border-[1.5px] border-blue-600 bg-blue-50 px-3 py-2.5 text-center text-xs font-semibold text-blue-700">
                Shapefile <span className="font-normal text-slate-400">.zip</span>
              </div>
            </section>

            <section>
              <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500">Extent</p>
              <label className="flex cursor-pointer gap-2.5 rounded-lg px-1 py-2 hover:bg-slate-50">
                <input
                  type="radio"
                  name="download-extent"
                  className="mt-1 accent-blue-600"
                  checked={extentMode === 'view'}
                  onChange={() => setExtentMode('view')}
                />
                <span>
                  <span className="block text-xs font-semibold text-slate-800">Current map view</span>
                  <span className="mt-0.5 block font-mono text-[11px] text-slate-400">{viewBboxLabel}</span>
                </span>
              </label>
              <label className="flex cursor-pointer gap-2.5 rounded-lg px-1 py-2 hover:bg-slate-50">
                <input
                  type="radio"
                  name="download-extent"
                  className="mt-1 accent-blue-600"
                  checked={extentMode === 'full'}
                  onChange={() => setExtentMode('full')}
                />
                <span>
                  <span className="block text-xs font-semibold text-slate-800">Full layer extent</span>
                  <span className="mt-0.5 block text-[11px] text-slate-400">All features in the selected layer(s)</span>
                </span>
              </label>
            </section>

            <section>
              <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Coordinate system
              </p>
              <Select value={crs} onValueChange={(v) => setCrs(v as DownloadCrs)}>
                <SelectTrigger className="h-9 w-full border-slate-200 bg-white text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="EPSG:4326" className="text-xs">
                    WGS 84 (EPSG:4326)
                  </SelectItem>
                  <SelectItem value="EPSG:32750" className="text-xs">
                    UTM Zone 50S (EPSG:32750)
                  </SelectItem>
                </SelectContent>
              </Select>
            </section>
          </div>

          <div className="border-t border-slate-100 px-4 py-3">
            <Button
              type="button"
              size="sm"
              className="h-9 w-full justify-center gap-1.5 bg-slate-900 text-xs text-white hover:bg-slate-800"
              disabled={selectedLayers.length === 0}
              onClick={prepareExport}
            >
              <Download className="h-3.5 w-3.5" />
              Prepare shapefile
            </Button>
            <p className="mt-2 font-mono text-[10px] leading-snug text-slate-400">
              Runs via GeoServer WFS · outputFormat=SHAPE-ZIP
            </p>
          </div>
        </>
      ) : null}

      {drawerState === 'preparing' ? (
        <>
          <div className="border-b border-slate-100 px-4 pb-3 pt-4">
            <h3 className="text-sm font-semibold text-slate-900">Preparing export</h3>
            <p className="mt-0.5 text-xs leading-snug text-slate-500">
              Clipping features and building the shapefile bundle.
            </p>
          </div>
          <div className="flex flex-1 flex-col justify-center px-4 py-8">
            <div className="h-1.5 overflow-hidden rounded bg-slate-200">
              <div
                className="h-full rounded bg-blue-600 transition-all duration-300"
                style={{ width: `${progressPct}%` }}
              />
            </div>
            <p className="mt-3 text-center text-xs text-slate-500">{progressText}</p>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="mt-4 h-8 text-xs text-slate-500"
              onClick={handleClose}
            >
              Cancel
            </Button>
          </div>
        </>
      ) : null}

      {drawerState === 'ready' && primaryFile ? (
        <>
          <div className="flex items-start justify-between gap-3 border-b border-slate-100 px-4 pb-3 pt-4">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">Export ready</h3>
              <p className="mt-0.5 text-xs leading-snug text-slate-500">
                Your shapefile bundle has been prepared.
              </p>
            </div>
            <button
              type="button"
              className="rounded p-1 text-slate-400 hover:bg-slate-50 hover:text-slate-600"
              onClick={handleClose}
              aria-label="Close download drawer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          <div className="flex flex-1 flex-col justify-center px-4 py-6">
            <div className="mx-auto mb-3 flex h-9 w-9 items-center justify-center rounded-full bg-green-100 text-green-600">
              <Check className="h-5 w-5" strokeWidth={2.5} />
            </div>
            <p className="text-center text-xs font-semibold text-slate-900">
              {readyFiles.length === 1
                ? primaryFile.filename
                : `${readyFiles.length} shapefile ZIPs downloaded`}
            </p>
            <p className="mt-1 text-center text-xs text-slate-500">
              {readyFiles.length === 1
                ? `${formatBytes(primaryFile.sizeBytes)} · ${primaryFile.crs}`
                : readyFiles.map((f) => f.filename).join(', ')}
            </p>
            <div className="mt-3 mb-4 flex flex-wrap justify-center gap-1">
              {['.shp', '.shx', '.dbf', '.prj', '.cpg'].map((ext) => (
                <span
                  key={ext}
                  className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[10px] text-slate-500"
                >
                  {ext}
                </span>
              ))}
            </div>
            <Button
              type="button"
              size="sm"
              className="h-9 w-full justify-center gap-1.5 bg-slate-900 text-xs text-white hover:bg-slate-800"
              onClick={() => {
                for (const file of readyFiles) {
                  triggerBlobDownload(file.blobUrl, file.filename);
                }
              }}
            >
              <Download className="h-3.5 w-3.5" />
              {readyFiles.length > 1 ? 'Download ZIPs again' : 'Download ZIP'}
            </Button>
            <button
              type="button"
              className="mt-2 w-full text-center text-xs font-semibold text-blue-600 hover:text-blue-700"
              onClick={resetToForm}
            >
              Start another export
            </button>
          </div>
        </>
      ) : null}
    </div>
  );
}
