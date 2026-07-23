import React, { useEffect, useMemo, useState } from 'react';
import DeckGL from '@deck.gl/react';
import { BitmapLayer } from '@deck.gl/layers';
import { TileLayer } from '@deck.gl/geo-layers';
import type { MapViewState } from '@deck.gl/core';
import { Loader2, MapPin, RefreshCw } from 'lucide-react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { cn } from '@/lib/utils';

export type WmsLayerOption = {
  value: string;
  label: string;
  bbox?: [number, number, number, number] | string | number[];
  title?: string;
  store?: string;
};

type DeckGLMapViewerProps = {
  /** Optional extra/pipeline layers merged with GeoServer workspace layers. */
  layers?: WmsLayerOption[];
  selectedLayer?: string;
  onLayerChange?: (layerName: string) => void;
  wmsBaseUrl?: string;
  bbox?: string | number[] | null;
  className?: string;
  title?: string;
  description?: string;
  /** GeoServer workspace to sync (default rice_monitoring). */
  workspace?: string;
  /** API base used to fetch /api/geoserver/layers. */
  apiBaseUrl?: string;
  /** When true (default), auto-load layers from GeoServer. */
  syncFromGeoserver?: boolean;
};

const DEFAULT_VIEW: MapViewState = {
  longitude: 115.1889,
  latitude: -8.4095,
  zoom: 8.5,
  pitch: 0,
  bearing: 0,
};

const FALLBACK_BBOX: [number, number, number, number] = [114.43, -8.85, 115.71, -8.06];

function parseBbox(input?: string | number[] | null): [number, number, number, number] | null {
  if (!input) return null;
  if (Array.isArray(input) && input.length >= 4) {
    return [Number(input[0]), Number(input[1]), Number(input[2]), Number(input[3])];
  }
  const nums = String(input)
    .replace(/[\[\]]/g, '')
    .split(/[,\s]+/)
    .map(Number)
    .filter((n) => !Number.isNaN(n));
  if (nums.length >= 4) return [nums[0], nums[1], nums[2], nums[3]];
  return null;
}

function bboxToViewState(bbox: [number, number, number, number]): MapViewState {
  const [minLon, minLat, maxLon, maxLat] = bbox;
  const longitude = (minLon + maxLon) / 2;
  const latitude = (minLat + maxLat) / 2;
  const lonSpan = Math.max(0.01, maxLon - minLon);
  const latSpan = Math.max(0.01, maxLat - minLat);
  const zoom = Math.max(5, Math.min(14, Math.floor(8 - Math.log2(Math.max(lonSpan, latSpan)))));
  return { longitude, latitude, zoom, pitch: 0, bearing: 0 };
}

function humanizeLayerName(name: string): string {
  return String(name || '')
    .replace(/^[^:]+:/, '')
    .replace(/[_-]+/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase())
    .trim();
}

function resolveBrowserWmsUrl(configured?: string, workspace = 'rice_monitoring') {
  if (configured) {
    const cleaned = configured.replace(/\/$/, '');
    // Prefer same-origin path when the configured URL points at localhost with a different port
    try {
      if (typeof window !== 'undefined') {
        const u = new URL(cleaned, window.location.origin);
        if (u.origin !== window.location.origin && /localhost|127\.0\.0\.1/.test(u.hostname)) {
          return `/geoserver/${workspace}/wms`;
        }
      }
    } catch {
      /* ignore */
    }
    return cleaned;
  }
  const fromEnv = import.meta.env.VITE_GEOSERVER_WMS_URL as string | undefined;
  if (fromEnv) return fromEnv.replace(/\/$/, '');
  return `/geoserver/${workspace}/wms`;
}

export default function DeckGLMapViewer({
  layers: externalLayers,
  selectedLayer,
  onLayerChange,
  wmsBaseUrl,
  bbox,
  className,
  title = 'GeoServer WMS Layer Viewer',
  description = 'Layers synced from GeoServer workspace rice_monitoring · deck.gl TileLayer + WMS GetMap',
  workspace = 'rice_monitoring',
  apiBaseUrl = '',
  syncFromGeoserver = true,
}: DeckGLMapViewerProps) {
  const [gsLayers, setGsLayers] = useState<WmsLayerOption[]>([]);
  const [gsWmsUrl, setGsWmsUrl] = useState<string>('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [internalLayer, setInternalLayer] = useState('');

  const loadGeoserverLayers = async () => {
    if (!syncFromGeoserver) return;
    try {
      setLoading(true);
      setError('');
      const base = String(apiBaseUrl || '').replace(/\/$/, '');
      const resp = await fetch(
        `${base}/api/geoserver/layers?workspace=${encodeURIComponent(workspace)}`,
        { headers: { Accept: 'application/json' } },
      );
      if (!resp.ok) {
        const detail = await resp.text();
        throw new Error(detail || `HTTP ${resp.status}`);
      }
      const data = await resp.json();
      const items = Array.isArray(data?.layers) ? data.layers : [];
      const mapped: WmsLayerOption[] = items.map(
        (ly: {
          qualified_name?: string;
          name?: string;
          title?: string;
          bbox?: number[];
          store?: string;
        }) => {
          const value = String(ly.qualified_name || `${workspace}:${ly.name || ''}`);
          const label = ly.title || humanizeLayerName(ly.name || value);
          return {
            value,
            label,
            title: ly.title,
            bbox: Array.isArray(ly.bbox) ? ly.bbox : undefined,
            store: ly.store,
          };
        },
      );
      setGsLayers(mapped);
      setGsWmsUrl(String(data?.wms_path || data?.wms_url || ''));
      if (mapped.length > 0) {
        setInternalLayer((prev) => {
          if (prev && mapped.some((m) => m.value === prev)) return prev;
          if (selectedLayer && mapped.some((m) => m.value === selectedLayer)) return selectedLayer;
          return mapped[0].value;
        });
      }
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      setGsLayers([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadGeoserverLayers();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspace, apiBaseUrl, syncFromGeoserver]);

  const options = useMemo(() => {
    const byValue = new Map<string, WmsLayerOption>();
    for (const opt of gsLayers) byValue.set(opt.value, opt);
    // Merge pipeline-provided layers (prefer GeoServer title if both exist)
    for (const opt of externalLayers || []) {
      if (!opt?.value) continue;
      const existing = byValue.get(opt.value);
      if (existing) {
        byValue.set(opt.value, {
          ...existing,
          label: opt.label || existing.label,
          bbox: opt.bbox || existing.bbox,
        });
      } else {
        byValue.set(opt.value, opt);
      }
    }
    return Array.from(byValue.values());
  }, [gsLayers, externalLayers]);

  useEffect(() => {
    if (selectedLayer) setInternalLayer(selectedLayer);
  }, [selectedLayer]);

  useEffect(() => {
    if (!internalLayer && options[0]?.value) {
      setInternalLayer(options[0].value);
    }
  }, [options, internalLayer]);

  const activeLayer = selectedLayer || internalLayer || options[0]?.value || '';
  const wmsUrl = resolveBrowserWmsUrl(wmsBaseUrl || gsWmsUrl, workspace);

  const activeOption = options.find((o) => o.value === activeLayer);
  const activeBbox =
    parseBbox(bbox) || parseBbox(activeOption?.bbox as string | number[] | undefined) || FALLBACK_BBOX;

  const [viewState, setViewState] = useState<MapViewState>(() =>
    options.length ? bboxToViewState(activeBbox) : DEFAULT_VIEW,
  );

  useEffect(() => {
    const next = parseBbox(bbox) || parseBbox(activeOption?.bbox as string | number[] | undefined);
    if (next) setViewState(bboxToViewState(next));
  }, [activeLayer, bbox, activeOption?.bbox]);

  const deckLayers = useMemo(() => {
    const osm = new TileLayer({
      id: 'osm-basemap',
      data: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
      minZoom: 0,
      maxZoom: 19,
      tileSize: 256,
      renderSubLayers: (props) => {
        const { boundingBox } = props.tile;
        return new BitmapLayer(props, {
          data: undefined,
          image: props.data,
          bounds: [boundingBox[0][0], boundingBox[0][1], boundingBox[1][0], boundingBox[1][1]],
        });
      },
    });

    if (!activeLayer) return [osm];

    const wms = new TileLayer({
      id: `wms-${activeLayer}`,
      data: wmsUrl,
      minZoom: 0,
      maxZoom: 18,
      tileSize: 256,
      extent: activeBbox,
      getTileData: async ({ bbox: tileBbox, signal }) => {
        const { west, south, east, north } = tileBbox as {
          west: number;
          south: number;
          east: number;
          north: number;
        };
        const params = new URLSearchParams({
          SERVICE: 'WMS',
          VERSION: '1.1.1',
          REQUEST: 'GetMap',
          LAYERS: activeLayer,
          STYLES: '',
          FORMAT: 'image/png',
          TRANSPARENT: 'true',
          SRS: 'EPSG:4326',
          WIDTH: '256',
          HEIGHT: '256',
          BBOX: `${west},${south},${east},${north}`,
        });
        const url = `${wmsUrl}?${params.toString()}`;
        const resp = await fetch(url, { signal, mode: 'cors' });
        if (!resp.ok) throw new Error(`WMS ${resp.status}`);
        const blob = await resp.blob();
        return createImageBitmap(blob);
      },
      renderSubLayers: (props) => {
        const { boundingBox } = props.tile;
        return new BitmapLayer(props, {
          data: undefined,
          image: props.data,
          bounds: [boundingBox[0][0], boundingBox[0][1], boundingBox[1][0], boundingBox[1][1]],
        });
      },
    });

    return [osm, wms];
  }, [activeLayer, activeBbox, wmsUrl]);

  const handleLayerChange = (value: string) => {
    setInternalLayer(value);
    onLayerChange?.(value);
  };

  return (
    <Card id="mapPreviewCard" className={cn('border-slate-200 bg-white shadow-sm hover:shadow-sm', className)}>
      <CardHeader className="flex flex-col gap-3 border-b border-slate-100 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <CardTitle className="flex items-center gap-2 text-base text-slate-900">
            <MapPin className="h-4 w-4 text-blue-600" />
            {title}
          </CardTitle>
          <CardDescription className="text-xs text-slate-500">{description}</CardDescription>
        </div>
        <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
          <label className="whitespace-nowrap text-xs text-slate-500">Selected Layer:</label>
          <Select value={activeLayer || undefined} onValueChange={handleLayerChange} disabled={loading || options.length === 0}>
            <SelectTrigger className="h-9 w-full border-slate-200 bg-white text-xs sm:w-80">
              <SelectValue placeholder={loading ? 'Loading layers…' : 'Select WMS layer'} />
            </SelectTrigger>
            <SelectContent>
              {options.map((opt) => (
                <SelectItem key={opt.value} value={opt.value} className="text-xs">
                  {opt.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-9 gap-1 border-slate-200 text-xs"
            onClick={loadGeoserverLayers}
            disabled={loading}
            title="Refresh layers from GeoServer"
          >
            {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
            Sync
          </Button>
        </div>
      </CardHeader>

      <CardContent className="space-y-4 pt-4">
        {error ? (
          <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
            Could not sync GeoServer layers: {error}
          </p>
        ) : null}

        <div className="relative overflow-hidden rounded-lg border border-slate-200 bg-slate-100">
          <div className="h-96 w-full">
            {loading && options.length === 0 ? (
              <div className="flex h-full items-center justify-center gap-2 text-xs text-slate-500">
                <Loader2 className="h-4 w-4 animate-spin" />
                Loading layers from workspace <code className="font-mono">{workspace}</code>…
              </div>
            ) : (
              <DeckGL
                controller
                viewState={viewState}
                onViewStateChange={({ viewState: next }) => setViewState(next as MapViewState)}
                layers={deckLayers}
                getTooltip={() => null}
                style={{ position: 'relative', width: '100%', height: '100%' }}
              />
            )}
          </div>

          <div className="absolute bottom-3 right-3 z-10 space-y-1.5 rounded-lg border border-slate-200 bg-white/95 p-3 text-xs shadow-lg backdrop-blur">
            <p className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-700">
              Layer Legend
            </p>
            <div className="flex items-center gap-2 text-slate-600">
              <span className="inline-block h-3 w-3 rounded-sm bg-emerald-500" /> Rice Extent / Vegetative
            </div>
            <div className="flex items-center gap-2 text-slate-600">
              <span className="inline-block h-3 w-3 rounded-sm bg-amber-500" /> Generative Phase
            </div>
            <div className="flex items-center gap-2 text-slate-600">
              <span className="inline-block h-3 w-3 rounded-sm bg-blue-500" /> Flooded / Land Prep
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-500 md:grid-cols-3">
          <div>
            <span className="text-slate-400">Workspace / Layer:</span>{' '}
            <span className="text-slate-800">{activeLayer || '—'}</span>
          </div>
          <div>
            <span className="text-slate-400">Bounding Box:</span>{' '}
            <span className="text-slate-800">[{activeBbox.map((n) => n.toFixed(4)).join(', ')}]</span>
          </div>
          <div className="min-w-0">
            <span className="text-slate-400">WMS Endpoint:</span>{' '}
            <Badge className="mt-1 max-w-full truncate border-blue-200 bg-blue-50 font-mono text-[10px] text-blue-700">
              {wmsUrl}
            </Badge>
            <span className="ml-2 text-[10px] text-slate-400">
              {options.length} layer{options.length === 1 ? '' : 's'}
            </span>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
