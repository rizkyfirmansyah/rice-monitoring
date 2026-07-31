import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import DeckGL from '@deck.gl/react';
import { BitmapLayer } from '@deck.gl/layers';
import { TileLayer } from '@deck.gl/geo-layers';
import { MapView, WebMercatorViewport } from '@deck.gl/core';
import type { Layer, MapViewState, PickingInfo } from '@deck.gl/core';
import {
  ChevronLeft,
  ChevronRight,
  Crosshair,
  Download,
  Layers,
  Loader2,
  MapPin,
  Maximize2,
  Minimize2,
  MousePointer2,
  RefreshCw,
  Expand,
  Minimize,
} from 'lucide-react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { CheckboxField } from '@/components/ui/checkbox-field';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { LayerDownloadDrawer } from '@/components/LayerDownloadDrawer';
import { cn } from '@/lib/utils';

export type BasemapId = 'osm' | 'google-satellite';

export type WmsLayerOption = {
  value: string;
  label: string;
  bbox?: [number, number, number, number] | string | number[];
  title?: string;
  store?: string;
};

export type MapLegendItem = {
  color: string;
  label: string;
};

type IdentityFeature = {
  layer: string;
  properties: Record<string, unknown>;
};

const DEFAULT_LEGEND: MapLegendItem[] = [
  { color: 'bg-emerald-500', label: 'Rice Extent / Vegetative' },
  { color: 'bg-amber-500', label: 'Generative Phase' },
  { color: 'bg-blue-500', label: 'Flooded / Land Prep' },
];

type DeckGLMapViewerProps = {
  /** Optional extra/pipeline layers merged with GeoServer workspace layers. */
  layers?: WmsLayerOption[];
  /** Ensures this layer is enabled in the multi-layer list. */
  selectedLayer?: string;
  onLayerChange?: (layerName: string) => void;
  wmsBaseUrl?: string;
  bbox?: string | number[] | null;
  /** Fit the map view to this EPSG:4326 bbox when it changes. */
  fitBounds?: [number, number, number, number] | null;
  /** Deck.gl overlay layers drawn above WMS tiles (e.g. AOI boundary). Always visible. */
  extraDeckLayers?: Layer[];
  /**
   * Temporary client-side overlays shown in the Layers panel (not GeoServer).
   * Visibility is toggled locally; layers are only drawn when enabled.
   */
  temporaryOverlays?: TemporaryMapOverlay[];
  /** Called on map click; return true to skip WMS GetFeatureInfo identify. */
  onMapClick?: (info: PickingInfo) => boolean | void;
  getTooltip?: (info: PickingInfo) => { text: string } | string | null;
  legendItems?: MapLegendItem[];
  showDownload?: boolean;
  showStatusBar?: boolean;
  mapHeightClassName?: string;
  className?: string;
  title?: string;
  description?: string;
  workspace?: string;
  apiBaseUrl?: string;
  syncFromGeoserver?: boolean;
};

export type TemporaryMapOverlay = {
  id: string;
  label: string;
  subtitle?: string;
  layers: Layer[];
  defaultVisible?: boolean;
};

/** Bali island extent (EPSG:4326) — map is constrained to this region. */
export const BALI_BBOX: [number, number, number, number] = [114.4, -8.9, 115.75, -8.0];

const BALI_MAX_BOUNDS: [[number, number], [number, number]] = [
  [BALI_BBOX[0], BALI_BBOX[1]],
  [BALI_BBOX[2], BALI_BBOX[3]],
];

const DEFAULT_VIEW: MapViewState = bboxToViewState(BALI_BBOX);

const mapView = new MapView({ id: 'map' });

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
  const zoom = Math.max(6, Math.min(11, Math.floor(9 - Math.log2(Math.max(lonSpan, latSpan)))));
  return { longitude, latitude, zoom, pitch: 0, bearing: 0 };
}

function humanizeLayerName(name: string): string {
  return String(name || '')
    .replace(/^[^:]+:/, '')
    .replace(/[_-]+/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase())
    .trim();
}

function layerShortName(qualified: string): string {
  return String(qualified || '').replace(/^[^:]+:/, '');
}

function resolveBrowserWmsUrl(configured?: string, workspace = 'rice_monitoring') {
  if (configured) {
    const cleaned = configured.replace(/\/$/, '');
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

function resolveBrowserWfsUrl(wmsUrl: string, workspace = 'rice_monitoring'): string {
  const cleaned = String(wmsUrl || '').replace(/\/$/, '');
  if (/\/wms$/i.test(cleaned)) return cleaned.replace(/\/wms$/i, '/wfs');
  if (/\/ows$/i.test(cleaned)) return cleaned;
  return `/geoserver/${workspace}/wfs`;
}

const GOOGLE_SATELLITE_SUBDOMAINS = ['mt0', 'mt1', 'mt2', 'mt3'] as const;

const BASEMAP_OPTIONS: { id: BasemapId; label: string }[] = [
  { id: 'osm', label: 'OpenStreetMap' },
  { id: 'google-satellite', label: 'Google Satellite' },
];

function resolveGoogleSatelliteTileUrl(x: number, y: number, z: number): string {
  const template =
    (import.meta.env.VITE_GOOGLE_SATELLITE_TILE_URL as string | undefined)?.trim() ||
    'https://{s}.google.com/vt/lyrs=s&hl=en&x={x}&y={y}&z={z}';
  const sub = GOOGLE_SATELLITE_SUBDOMAINS[(x + y) % GOOGLE_SATELLITE_SUBDOMAINS.length];
  return template.replace('{s}', sub).replace('{x}', String(x)).replace('{y}', String(y)).replace('{z}', String(z));
}

function loadTileImageBitmap(url: string, signal?: AbortSignal): Promise<ImageBitmap> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = 'anonymous';

    const cleanup = () => {
      signal?.removeEventListener('abort', onAbort);
    };
    const onAbort = () => {
      cleanup();
      img.src = '';
      reject(new DOMException('Aborted', 'AbortError'));
    };

    img.onload = () => {
      cleanup();
      createImageBitmap(img).then(resolve).catch(reject);
    };
    img.onerror = () => {
      cleanup();
      reject(new Error(`Failed to load tile: ${url}`));
    };

    signal?.addEventListener('abort', onAbort);
    img.src = url;
  });
}

function createBasemapLayer(basemapId: BasemapId) {
  if (basemapId === 'google-satellite') {
    return new TileLayer({
      id: 'google-satellite-basemap',
      data: 'google-satellite',
      minZoom: 0,
      maxZoom: 21,
      tileSize: 256,
      getTileData: ({ index, signal }) => {
        const { x, y, z } = index;
        return loadTileImageBitmap(resolveGoogleSatelliteTileUrl(x, y, z), signal);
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
  }

  return new TileLayer({
    id: 'osm-basemap',
    data: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    minZoom: 0,
    maxZoom: 21,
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
}

function createWmsTileLayer(layerId: string, wmsUrl: string, extent: [number, number, number, number]) {
  return new TileLayer({
    id: `wms-${layerId.replace(/[^a-zA-Z0-9_-]/g, '_')}`,
    data: wmsUrl,
    minZoom: 0,
    maxZoom: 21,
    tileSize: 256,
    extent,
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
        LAYERS: layerId,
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
}

function parseGeoJsonFeatures(data: unknown, fallbackLayer: string): IdentityFeature[] {
  if (!data || typeof data !== 'object') return [];
  const root = data as Record<string, unknown>;
  const features = Array.isArray(root.features) ? root.features : [];
  return features.map((raw) => {
    const feature = raw as Record<string, unknown>;
    const props = (feature.properties as Record<string, unknown>) || {};
    const layer =
      String(props.layer_name || props.layer || props.Layer || fallbackLayer || 'unknown').trim() ||
      fallbackLayer;
    return { layer, properties: props };
  });
}

function formatPropertyValue(value: unknown): string {
  if (value == null) return '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

function IdentityResultsPanel({
  features,
  htmlFallback,
  error,
  loading,
  clickCoordinate,
  onClose,
}: {
  features: IdentityFeature[];
  htmlFallback: string;
  error: string;
  loading: boolean;
  clickCoordinate: [number, number] | null;
  onClose: () => void;
}) {
  if (!loading && !error && features.length === 0 && !htmlFallback) return null;

  return (
    <div className="rounded-lg border border-slate-200 bg-white shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-100 px-3 py-2">
        <div>
          <p className="text-xs font-semibold text-slate-800">Identify Results</p>
          {clickCoordinate ? (
            <p className="font-mono text-[10px] text-slate-500">
              {clickCoordinate[0].toFixed(5)}, {clickCoordinate[1].toFixed(5)}
            </p>
          ) : null}
        </div>
        <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={onClose}>
          Clear
        </Button>
      </div>

      <div className="max-h-56 overflow-y-auto p-3">
        {loading ? (
          <div className="flex items-center gap-2 text-xs text-slate-500">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            Querying GeoServer GetFeatureInfo…
          </div>
        ) : null}

        {error ? (
          <p className="rounded-md border border-red-200 bg-red-50 px-2 py-1.5 text-xs text-red-700">{error}</p>
        ) : null}

        {!loading && !error && features.length === 0 && !htmlFallback ? (
          <p className="text-xs text-slate-500">No features found at this location.</p>
        ) : null}

        {features.map((feat, idx) => (
          <div key={`${feat.layer}-${idx}`} className={cn('space-y-2', idx > 0 && 'mt-4 border-t border-slate-100 pt-4')}>
            <Badge variant="outline" className="border-blue-200 bg-blue-50 font-mono text-[10px] text-blue-700">
              {layerShortName(feat.layer)}
            </Badge>
            <table className="w-full text-left text-xs">
              <tbody>
                {Object.entries(feat.properties)
                  .filter(([key]) => !['geom', 'geometry', 'the_geom'].includes(key.toLowerCase()))
                  .map(([key, value]) => (
                    <tr key={key} className="border-b border-slate-50 last:border-0">
                      <th className="py-1 pr-3 align-top font-medium text-slate-500">{key}</th>
                      <td className="py-1 font-mono text-slate-800">{formatPropertyValue(value)}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        ))}

        {!loading && htmlFallback ? (
          <div
            className="prose prose-xs max-w-none text-slate-700"
            dangerouslySetInnerHTML={{ __html: htmlFallback }}
          />
        ) : null}
      </div>
    </div>
  );
}

export default function DeckGLMapViewer({
  layers: externalLayers,
  selectedLayer,
  onLayerChange,
  wmsBaseUrl,
  fitBounds = null,
  extraDeckLayers = [],
  temporaryOverlays = [],
  onMapClick,
  getTooltip,
  legendItems = DEFAULT_LEGEND,
  showDownload = true,
  showStatusBar = true,
  mapHeightClassName = 'h-96',
  className,
  title = 'GeoServer WMS Layer Viewer',
  description = 'Multi-layer WMS preview for Bali · toggle overlays and identify polygon attributes',
  workspace = 'rice_monitoring',
  apiBaseUrl = '',
  syncFromGeoserver = true,
}: DeckGLMapViewerProps) {
  const mapContainerRef = useRef<HTMLDivElement>(null);

  const [gsLayers, setGsLayers] = useState<WmsLayerOption[]>([]);
  const [gsWmsUrl, setGsWmsUrl] = useState<string>('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [activeLayers, setActiveLayers] = useState<string[]>([]);
  const [activeTemporaryOverlays, setActiveTemporaryOverlays] = useState<string[]>(() =>
    temporaryOverlays.filter((o) => o.defaultVisible !== false).map((o) => o.id),
  );
  const knownTemporaryOverlayIdsRef = useRef<Set<string>>(
    new Set(temporaryOverlays.map((o) => o.id)),
  );
  const [viewState, setViewState] = useState<MapViewState>(DEFAULT_VIEW);
  const [identifyEnabled, setIdentifyEnabled] = useState(true);
  const [identityLoading, setIdentityLoading] = useState(false);
  const [identityFeatures, setIdentityFeatures] = useState<IdentityFeature[]>([]);
  const [identityHtml, setIdentityHtml] = useState('');
  const [identityError, setIdentityError] = useState('');
  const [clickCoordinate, setClickCoordinate] = useState<[number, number] | null>(null);
  const [basemapId, setBasemapId] = useState<BasemapId>('osm');
  const [downloadOpen, setDownloadOpen] = useState(false);
  const [mapSize, setMapSize] = useState({ width: 800, height: 384 });
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [layersPanelOpen, setLayersPanelOpen] = useState(true);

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
      setActiveLayers((prev) => {
        const valid = prev.filter((id) => mapped.some((m) => m.value === id));
        if (valid.length > 0) return valid;
        if (selectedLayer && mapped.some((m) => m.value === selectedLayer)) return [selectedLayer];
        return mapped[0]?.value ? [mapped[0].value] : [];
      });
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

  useEffect(() => {
    const el = mapContainerRef.current;
    if (!el) return;
    const update = () => {
      setMapSize({ width: el.clientWidth || 800, height: el.clientHeight || 384 });
    };
    update();
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(update) : null;
    ro?.observe(el);
    window.addEventListener('resize', update);
    return () => {
      ro?.disconnect();
      window.removeEventListener('resize', update);
    };
  }, []);

  const options = useMemo(() => {
    const byValue = new Map<string, WmsLayerOption>();
    for (const opt of gsLayers) byValue.set(opt.value, opt);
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
    if (!selectedLayer) return;
    setActiveLayers((prev) => {
      if (prev.includes(selectedLayer)) return prev;
      return [...prev, selectedLayer];
    });
    onLayerChange?.(selectedLayer);
  }, [selectedLayer, onLayerChange]);

  useEffect(() => {
    if (!fitBounds || fitBounds.length < 4) return;
    const [minLon, minLat, maxLon, maxLat] = fitBounds;
    if (![minLon, minLat, maxLon, maxLat].every(Number.isFinite)) return;
    setViewState(bboxToViewState([minLon, minLat, maxLon, maxLat]));
  }, [fitBounds?.[0], fitBounds?.[1], fitBounds?.[2], fitBounds?.[3]]);

  // Keep temporary overlay visibility in sync when overlays are added/removed.
  useEffect(() => {
    const ids = new Set(temporaryOverlays.map((o) => o.id));
    const known = knownTemporaryOverlayIdsRef.current;
    setActiveTemporaryOverlays((prev) => {
      const kept = prev.filter((id) => ids.has(id));
      const next = [...kept];
      for (const overlay of temporaryOverlays) {
        if (known.has(overlay.id)) continue;
        if (overlay.defaultVisible === false) continue;
        if (!next.includes(overlay.id)) next.push(overlay.id);
      }
      return next;
    });
    knownTemporaryOverlayIdsRef.current = ids;
  }, [temporaryOverlays]);

  const wmsUrl = resolveBrowserWmsUrl(wmsBaseUrl || gsWmsUrl, workspace);
  const wfsUrl = resolveBrowserWfsUrl(wmsUrl, workspace);
  const mapExtent = BALI_BBOX;

  const visibleTemporaryLayers = useMemo(() => {
    return temporaryOverlays
      .filter((overlay) => activeTemporaryOverlays.includes(overlay.id))
      .flatMap((overlay) => overlay.layers);
  }, [temporaryOverlays, activeTemporaryOverlays]);

  const deckLayers = useMemo(() => {
    const basemap = createBasemapLayer(basemapId);
    const overlays = activeLayers.map((layerId) => createWmsTileLayer(layerId, wmsUrl, mapExtent));
    return [basemap, ...overlays, ...extraDeckLayers, ...visibleTemporaryLayers];
  }, [activeLayers, basemapId, wmsUrl, mapExtent, extraDeckLayers, visibleTemporaryLayers]);

  const toggleLayer = (layerId: string, enabled: boolean) => {
    setActiveLayers((prev) => {
      const next = enabled
        ? prev.includes(layerId)
          ? prev
          : [...prev, layerId]
        : prev.filter((id) => id !== layerId);
      if (enabled && next.length === 1) onLayerChange?.(layerId);
      return next;
    });
  };

  const toggleTemporaryOverlay = (overlayId: string, enabled: boolean) => {
    setActiveTemporaryOverlays((prev) =>
      enabled
        ? prev.includes(overlayId)
          ? prev
          : [...prev, overlayId]
        : prev.filter((id) => id !== overlayId),
    );
  };

  const selectAllLayers = () => {
    const all = options.map((o) => o.value);
    setActiveLayers(all);
    if (all[0]) onLayerChange?.(all[0]);
  };

  const clearAllLayers = () => setActiveLayers([]);

  const activeTempCount = temporaryOverlays.filter((o) => activeTemporaryOverlays.includes(o.id)).length;
  const activeOverlayCount = activeLayers.length + activeTempCount;
  const totalOverlayCount = options.length + temporaryOverlays.length;

  const fitBali = () => setViewState(bboxToViewState(BALI_BBOX));

  const clearIdentity = () => {
    setIdentityFeatures([]);
    setIdentityHtml('');
    setIdentityError('');
    setClickCoordinate(null);
  };

  const runIdentify = useCallback(
    async (info: PickingInfo) => {
      if (!identifyEnabled || activeLayers.length === 0) return;

      const container = mapContainerRef.current;
      const width = container?.clientWidth ?? 800;
      const height = container?.clientHeight ?? 384;
      const x = Math.round(info.x ?? 0);
      const y = Math.round(info.y ?? 0);
      const coordinate = info.coordinate as [number, number] | undefined;

      if (!coordinate) return;

      setClickCoordinate([coordinate[0], coordinate[1]]);
      setIdentityLoading(true);
      setIdentityError('');
      setIdentityFeatures([]);
      setIdentityHtml('');

      const viewport = new WebMercatorViewport({ ...viewState, width, height });
      const bounds = viewport.getBounds();
      const bboxStr = `${bounds[0]},${bounds[1]},${bounds[2]},${bounds[3]}`;
      const queryLayers = activeLayers.join(',');

      const buildParams = (infoFormat: string) =>
        new URLSearchParams({
          SERVICE: 'WMS',
          VERSION: '1.1.1',
          REQUEST: 'GetFeatureInfo',
          LAYERS: queryLayers,
          QUERY_LAYERS: queryLayers,
          INFO_FORMAT: infoFormat,
          FEATURE_COUNT: '20',
          X: String(x),
          Y: String(y),
          SRS: 'EPSG:4326',
          WIDTH: String(width),
          HEIGHT: String(height),
          BBOX: bboxStr,
        });

      try {
        let parsed: IdentityFeature[] = [];

        const jsonResp = await fetch(`${wmsUrl}?${buildParams('application/json').toString()}`, {
          mode: 'cors',
        });
        if (jsonResp.ok) {
          const contentType = jsonResp.headers.get('content-type') || '';
          if (contentType.includes('json')) {
            const json = await jsonResp.json();
            parsed = parseGeoJsonFeatures(json, layerShortName(activeLayers[0]));
          }
        }

        if (parsed.length > 0) {
          setIdentityFeatures(parsed);
          return;
        }

        const htmlResp = await fetch(`${wmsUrl}?${buildParams('text/html').toString()}`, { mode: 'cors' });
        if (!htmlResp.ok) {
          throw new Error(`GetFeatureInfo HTTP ${htmlResp.status}`);
        }
        const html = await htmlResp.text();
        if (/no features were found|search returned no results/i.test(html)) {
          setIdentityFeatures([]);
          return;
        }
        setIdentityHtml(html);
      } catch (e: unknown) {
        const msg = e instanceof Error ? e.message : String(e);
        setIdentityError(msg || 'Identify query failed');
      } finally {
        setIdentityLoading(false);
      }
    },
    [activeLayers, identifyEnabled, viewState, wmsUrl],
  );

  const handleMapClick = useCallback(
    (info: PickingInfo) => {
      const skipIdentify = onMapClick?.(info) === true;
      if (skipIdentify) return;
      void runIdentify(info);
    },
    [onMapClick, runIdentify],
  );

  return (
    <div
      className={cn(
        isFullscreen && 'fixed inset-x-0 bottom-0 top-16 z-40 overflow-auto bg-slate-950/30 p-3 backdrop-blur-sm md:top-20 md:p-4',
      )}
    >
      <Card
        id="mapPreviewCard"
        className={cn(
          'relative border-slate-200 bg-white shadow-sm hover:shadow-sm',
          isFullscreen && 'mx-auto min-h-full w-full max-w-none',
          className,
        )}
      >
      <Button
        type="button"
        variant="outline"
        size="icon"
        className="absolute right-3 top-3 z-20 h-9 w-9 border-slate-200 bg-white"
        onClick={() => setIsFullscreen((prev) => !prev)}
        title={isFullscreen ? 'Exit fullscreen' : 'Open fullscreen'}
      >
        {isFullscreen ? <Minimize className="h-4 w-4" /> : <Expand className="h-4 w-4" />}
      </Button>
      <CardHeader className="flex flex-col gap-3 border-b border-slate-100 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <CardTitle className="flex items-center gap-2 text-base text-slate-900">
            <MapPin className="h-4 w-4 text-blue-600" />
            {title}
          </CardTitle>
          <CardDescription className="text-xs text-slate-500">{description}</CardDescription>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-2">
            <label className="whitespace-nowrap text-xs text-slate-500">Basemap:</label>
            <Select value={basemapId} onValueChange={(value) => setBasemapId(value as BasemapId)}>
              <SelectTrigger className="h-9 w-[11.5rem] border-slate-200 bg-white text-xs">
                <SelectValue placeholder="Select basemap" />
              </SelectTrigger>
              <SelectContent>
                {BASEMAP_OPTIONS.map((opt) => (
                  <SelectItem key={opt.id} value={opt.id} className="text-xs">
                    {opt.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <Button
            type="button"
            variant={identifyEnabled ? 'default' : 'outline'}
            size="sm"
            className={cn('h-9 gap-1 text-xs', identifyEnabled && 'bg-blue-600 hover:bg-blue-700')}
            onClick={() => setIdentifyEnabled((v) => !v)}
            title="Toggle identify tool (click map for attribute table)"
          >
            {identifyEnabled ? <Crosshair className="h-3.5 w-3.5" /> : <MousePointer2 className="h-3.5 w-3.5" />}
            
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-9 gap-1 border-slate-200 text-xs"
            onClick={fitBali}
            title="Fit map to Bali extent"
          >
            <Maximize2 className="h-3.5 w-3.5" />
            
          </Button>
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
            
          </Button>
          {showDownload ? (
            <Button
              type="button"
              size="sm"
              className="h-9 gap-1.5 bg-slate-900 text-xs text-white hover:bg-slate-800 disabled:bg-slate-200 disabled:text-slate-400"
              disabled={activeLayers.length === 0}
              onClick={() => setDownloadOpen(true)}
              title="Download selected layers as shapefile ZIP"
            >
              <Download className="h-3.5 w-3.5" />
              Download
              <span
                className={cn(
                  'ml-0.5 rounded-full px-1.5 py-0.5 text-[10px] font-semibold leading-none',
                  activeLayers.length === 0
                    ? 'bg-slate-300/60 text-slate-500'
                    : 'bg-white/20 text-white',
                )}
              >
                {activeLayers.length}
              </span>
            </Button>
          ) : null}
        </div>
      </CardHeader>

      <CardContent className="space-y-4 pt-4">
        {error ? (
          <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
            Could not sync GeoServer layers: {error}
          </p>
        ) : null}

        <div className="flex flex-col gap-4 lg:flex-row">
          {layersPanelOpen ? (
            <aside className="w-full shrink-0 rounded-lg border border-slate-200 bg-slate-50 lg:w-64">
              <div className="flex items-center justify-between gap-2 border-b border-slate-200 px-3 py-2">
                <p className="text-xs font-semibold text-slate-700">
                  Layers
                  <span className="ml-1 font-normal text-slate-400">
                    ({activeOverlayCount}/{totalOverlayCount})
                  </span>
                </p>
                <div className="flex items-center gap-2">
                  <div className="flex gap-1">
                    <button
                      type="button"
                      className="text-[10px] text-blue-600 hover:underline"
                      onClick={selectAllLayers}
                      disabled={options.length === 0}
                    >
                      All
                    </button>
                    <span className="text-slate-300">·</span>
                    <button
                      type="button"
                      className="text-[10px] text-blue-600 hover:underline"
                      onClick={clearAllLayers}
                      disabled={activeLayers.length === 0}
                    >
                      None
                    </button>
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-7 w-7 text-slate-500 hover:text-slate-800"
                    onClick={() => setLayersPanelOpen(false)}
                    title="Collapse layers panel"
                  >
                    <ChevronLeft className="h-4 w-4" />
                  </Button>
                </div>
              </div>
              <div className="max-h-52 space-y-1 overflow-y-auto p-2 lg:max-h-96">
                {temporaryOverlays.length > 0 ? (
                  <div className="mb-2 space-y-1 border-b border-slate-200 pb-2">
                    <p className="px-2 pt-1 text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                      Temporary
                    </p>
                    {temporaryOverlays.map((overlay) => (
                      <CheckboxField
                        key={overlay.id}
                        checked={activeTemporaryOverlays.includes(overlay.id)}
                        className="rounded-md px-2 py-1.5 hover:bg-white"
                        label={
                          <span className="block">
                            <span className="block text-xs font-medium text-slate-800">{overlay.label}</span>
                            {overlay.subtitle ? (
                              <span className="block truncate text-[10px] text-slate-400">{overlay.subtitle}</span>
                            ) : null}
                          </span>
                        }
                        onChange={(checked) => toggleTemporaryOverlay(overlay.id, checked)}
                      />
                    ))}
                  </div>
                ) : null}
                {loading && options.length === 0 ? (
                  <div className="flex items-center gap-2 px-1 py-2 text-xs text-slate-500">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Loading…
                  </div>
                ) : null}
                {options.map((opt) => (
                  <CheckboxField
                    key={opt.value}
                    checked={activeLayers.includes(opt.value)}
                    disabled={loading}
                    className="rounded-md px-2 py-1.5 hover:bg-white"
                    label={
                      <span className="block">
                        <span className="block text-xs font-medium text-slate-800">{opt.label}</span>
                        <span className="block truncate font-mono text-[10px] text-slate-400">
                          {layerShortName(opt.value)}
                        </span>
                      </span>
                    }
                    onChange={(checked) => toggleLayer(opt.value, checked)}
                  />
                ))}
                {!loading && options.length === 0 && temporaryOverlays.length === 0 ? (
                  <p className="px-2 py-3 text-xs text-slate-500">No layers in workspace {workspace}.</p>
                ) : null}
              </div>
            </aside>
          ) : (
            <div className="flex shrink-0 items-start lg:flex-col">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-9 gap-1.5 border-slate-200 bg-slate-50 text-xs text-slate-700 hover:bg-white"
                onClick={() => setLayersPanelOpen(true)}
                title="Expand layers panel"
              >
                <Layers className="h-3.5 w-3.5" />
                Layers
                <span className="font-normal text-slate-400">
                  ({activeOverlayCount}/{totalOverlayCount})
                </span>
                <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
              </Button>
            </div>
          )}

          <div className="min-w-0 flex-1 space-y-3">
            <div
              ref={mapContainerRef}
              className={cn(
                'relative overflow-hidden rounded-lg border border-slate-200 bg-slate-100',
                identifyEnabled && 'cursor-crosshair',
              )}
            >
              <div className={cn('w-full', isFullscreen ? 'h-[75vh]' : mapHeightClassName)}>
                {loading && options.length === 0 ? (
                  <div className="flex h-full items-center justify-center gap-2 text-xs text-slate-500">
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Loading layers from workspace <code className="font-mono">{workspace}</code>…
                  </div>
                ) : (
                  <DeckGL
                    views={mapView}
                    controller={{ dragRotate: false, maxBounds: BALI_MAX_BOUNDS }}
                    viewState={viewState}
                    onViewStateChange={({ viewState: next }) => setViewState(next as MapViewState)}
                    layers={deckLayers}
                    getTooltip={getTooltip || (() => null)}
                    onClick={handleMapClick}
                    style={{ position: 'relative', width: '100%', height: '100%' }}
                  />
                )}
              </div>

              {legendItems.length > 0 ? (
                <div
                  className={cn(
                    'absolute bottom-3 right-3 z-10 space-y-1.5 rounded-lg border border-slate-200 bg-white/95 p-3 text-xs shadow-lg backdrop-blur',
                    downloadOpen && 'hidden',
                  )}
                >
                  <p className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-700">Layer Legend</p>
                  {legendItems.map((item) => (
                    <div key={item.label} className="flex items-center gap-2 text-slate-600">
                      <span className={cn('inline-block h-3 w-3 rounded-sm', item.color)} /> {item.label}
                    </div>
                  ))}
                </div>
              ) : null}

              {identifyEnabled && !downloadOpen ? (
                <div className="absolute left-3 top-3 z-10 rounded-md border border-blue-200 bg-blue-50/95 px-2 py-1 text-[10px] font-medium text-blue-700 shadow-sm backdrop-blur">
                  Identify active — click a polygon
                </div>
              ) : null}

              {showDownload ? (
                <LayerDownloadDrawer
                  open={downloadOpen}
                  onClose={() => setDownloadOpen(false)}
                  selectedLayers={activeLayers}
                  onRemoveLayer={(layerId) => toggleLayer(layerId, false)}
                  viewState={viewState}
                  mapWidth={mapSize.width}
                  mapHeight={mapSize.height}
                  wfsBaseUrl={wfsUrl}
                  layerShortName={layerShortName}
                />
              ) : null}
            </div>

            <IdentityResultsPanel
              features={identityFeatures}
              htmlFallback={identityHtml}
              error={identityError}
              loading={identityLoading}
              clickCoordinate={clickCoordinate}
              onClose={clearIdentity}
            />
          </div>
        </div>

        {showStatusBar ? (
          <div className="grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-500 md:grid-cols-4">
            <div>
              <span className="text-slate-400">Basemap:</span>{' '}
              <span className="text-slate-800">
                {BASEMAP_OPTIONS.find((b) => b.id === basemapId)?.label || basemapId}
              </span>
            </div>
            <div>
              <span className="text-slate-400">Active layers:</span>{' '}
              <span className="text-slate-800">
                {activeLayers.length ? activeLayers.map((l) => layerShortName(l)).join(', ') : '—'}
              </span>
            </div>
            <div>
              <span className="text-slate-400">Bali bounds:</span>{' '}
              <span className="text-slate-800">[{mapExtent.map((n) => n.toFixed(4)).join(', ')}]</span>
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
        ) : null}
      </CardContent>
      </Card>
    </div>
  );
}
