import React, { useCallback, useEffect, useMemo, useState } from 'react';
import DeckGL from '@deck.gl/react';
import { GeoJsonLayer, BitmapLayer } from '@deck.gl/layers';
import { TileLayer } from '@deck.gl/geo-layers';
import { MapView } from '@deck.gl/core';
import type { MapViewState, PickingInfo } from '@deck.gl/core';
import { Crosshair, Download, FolderOpen, Loader2, MapPin, Maximize2, Minimize2, MousePointer2 } from 'lucide-react';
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
import { BALI_BBOX, type BasemapId } from './DeckGLMapViewer';

type GeoJson = GeoJSON.FeatureCollection | GeoJSON.Feature | null | undefined;

type DeckGLGeoJsonMapProps = {
  geojson?: GeoJson;
  loading?: boolean;
  className?: string;
  title?: string;
  description?: string;
  shapefilePath?: string | null;
  sampleCount?: number | null;
  labelCounts?: Record<string, number> | null;
  downloadUrl?: string;
  onChangeShapefile?: () => void;
  changeShapefileDisabled?: boolean;
};

const BALI_MAX_BOUNDS: [[number, number], [number, number]] = [
  [BALI_BBOX[0], BALI_BBOX[1]],
  [BALI_BBOX[2], BALI_BBOX[3]],
];

const mapView = new MapView({ id: 'training-map' });

const BASEMAP_OPTIONS: { id: BasemapId; label: string }[] = [
  { id: 'osm', label: 'OpenStreetMap' },
  { id: 'google-satellite', label: 'Google Satellite' },
];

const GOOGLE_SATELLITE_SUBDOMAINS = ['mt0', 'mt1', 'mt2', 'mt3'] as const;

function bboxToViewState(bbox: [number, number, number, number]): MapViewState {
  const [minLon, minLat, maxLon, maxLat] = bbox;
  const longitude = (minLon + maxLon) / 2;
  const latitude = (minLat + maxLat) / 2;
  const lonSpan = Math.max(0.01, maxLon - minLon);
  const latSpan = Math.max(0.01, maxLat - minLat);
  const zoom = Math.max(6, Math.min(11, Math.floor(9 - Math.log2(Math.max(lonSpan, latSpan)))));
  return { longitude, latitude, zoom, pitch: 0, bearing: 0 };
}

const DEFAULT_VIEW: MapViewState = bboxToViewState(BALI_BBOX);

function labelVal(props: Record<string, unknown> | null | undefined): number | null {
  if (!props) return null;
  const v = props.value;
  if (v === 0 || v === 1) return Number(v);
  const cls = String(props.class || '')
    .toLowerCase()
    .replace(/\s|-/g, '');
  if (cls === 'rice' || cls === 'ricearea') return 1;
  if (cls === 'nonrice') return 0;
  return null;
}

function getFeatureColor(feature: GeoJSON.Feature): [number, number, number, number] {
  const lv = labelVal(feature.properties as Record<string, unknown>);
  if (lv === 1) return [22, 163, 74, 180];
  if (lv === 0) return [220, 38, 38, 180];
  return [37, 99, 235, 180];
}

function formatPropertyValue(value: unknown): string {
  if (value == null) return '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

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
      maxZoom: 20,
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
    maxZoom: 20,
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

function featureCount(geojson: GeoJson): number {
  if (!geojson) return 0;
  if (geojson.type === 'FeatureCollection') return geojson.features?.length || 0;
  if (geojson.type === 'Feature') return 1;
  return 0;
}

export default function DeckGLGeoJsonMap({
  geojson,
  loading = false,
  className,
  title = 'Training Samples Map Viewer',
  description = 'Rice / non-rice point samples for Bali · toggle basemap and identify feature attributes',
  shapefilePath,
  sampleCount,
  labelCounts,
  downloadUrl,
  onChangeShapefile,
  changeShapefileDisabled = false,
}: DeckGLGeoJsonMapProps) {
  const [viewState, setViewState] = useState<MapViewState>(DEFAULT_VIEW);
  const [basemapId, setBasemapId] = useState<BasemapId>('osm');
  const [identifyEnabled, setIdentifyEnabled] = useState(true);
  const [selectedFeature, setSelectedFeature] = useState<GeoJSON.Feature | null>(null);
  const [clickCoordinate, setClickCoordinate] = useState<[number, number] | null>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);

  useEffect(() => {
    setViewState(bboxToViewState(BALI_BBOX));
  }, [geojson]);

  const layers = useMemo(() => {
    const basemap = createBasemapLayer(basemapId);
    const geo = new GeoJsonLayer({
      id: 'training-samples',
      data: geojson || { type: 'FeatureCollection', features: [] },
      pickable: true,
      stroked: true,
      filled: true,
      getFillColor: (f: GeoJSON.Feature) => getFeatureColor(f),
      getLineColor: (f: GeoJSON.Feature) => {
        const c = getFeatureColor(f);
        return [c[0], c[1], c[2], 230];
      },
      lineWidthMinPixels: 1,
      getPointRadius: 4,
      pointRadiusMinPixels: 3,
      autoHighlight: true,
      highlightColor: [59, 130, 246, 180],
    });
    return [basemap, geo];
  }, [basemapId, geojson]);

  const fitBali = () => setViewState(bboxToViewState(BALI_BBOX));

  const clearIdentity = () => {
    setSelectedFeature(null);
    setClickCoordinate(null);
  };

  const runIdentify = useCallback(
    (info: PickingInfo) => {
      if (!identifyEnabled) return;
      const coordinate = info.coordinate as [number, number] | undefined;
      if (coordinate) setClickCoordinate([coordinate[0], coordinate[1]]);

      const feature = info.object as GeoJSON.Feature | undefined;
      if (feature) {
        setSelectedFeature(feature);
      } else {
        setSelectedFeature(null);
      }
    },
    [identifyEnabled],
  );

  const count = sampleCount ?? featureCount(geojson);
  const riceCount = labelCounts?.['1'] ?? labelCounts?.['rice'];
  const nonRiceCount = labelCounts?.['0'] ?? labelCounts?.['nonrice'] ?? labelCounts?.['non_rice'];

  return (
    <div
      className={cn(
        isFullscreen && 'fixed inset-x-0 bottom-0 top-16 z-40 overflow-auto bg-slate-950/30 p-3 backdrop-blur-sm md:top-20 md:p-4',
      )}
    >
      <Card
        id="trainingSamplesMapCard"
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
        {isFullscreen ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
      </Button>
      <CardHeader className="flex flex-col gap-3 border-b border-slate-100 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <CardTitle className="flex items-center gap-2 text-base text-slate-900">
            <MapPin className="h-4 w-4 text-blue-600" />
            {title}
          </CardTitle>
          <CardDescription className="text-xs text-slate-500">{description}</CardDescription>
          {shapefilePath ? (
            <p className="mt-1 truncate font-mono text-[11px] text-slate-500" title={shapefilePath}>
              {shapefilePath}
            </p>
          ) : null}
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
            title="Toggle identify tool (click sample for attribute table)"
          >
            {identifyEnabled ? <Crosshair className="h-3.5 w-3.5" /> : <MousePointer2 className="h-3.5 w-3.5" />}
            Identify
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
            Fit Bali
          </Button>
          {downloadUrl ? (
            <Button type="button" variant="outline" size="sm" className="h-9 gap-1 border-slate-200 text-xs" asChild>
              <a href={downloadUrl} target="_blank" rel="noreferrer">
                <Download className="h-3.5 w-3.5" />
                Download Current Shapefile
              </a>
            </Button>
          ) : null}
          {onChangeShapefile ? (
            <Button
              type="button"
              size="sm"
              className="h-9 gap-1 bg-amber-500 text-xs text-white hover:bg-amber-600"
              onClick={onChangeShapefile}
              disabled={changeShapefileDisabled}
            >
              <FolderOpen className="h-3.5 w-3.5" />
              Change Current Shapefile
            </Button>
          ) : null}
        </div>
      </CardHeader>

      <CardContent className="space-y-4 pt-4">
        <div className="relative overflow-hidden rounded-lg border border-slate-200 bg-slate-100">
          <div className={cn(isFullscreen ? 'h-[75vh] w-full' : 'h-96 w-full', identifyEnabled && 'cursor-crosshair')}>
            {loading ? (
              <div className="flex h-full items-center justify-center gap-2 text-xs text-slate-500">
                <Loader2 className="h-4 w-4 animate-spin" />
                Loading training samples…
              </div>
            ) : (
              <DeckGL
                views={mapView}
                controller={{ dragRotate: false, maxBounds: BALI_MAX_BOUNDS }}
                viewState={viewState}
                onViewStateChange={({ viewState: next }) => setViewState(next as MapViewState)}
                layers={layers}
                getTooltip={() => null}
                onClick={runIdentify}
                style={{ position: 'relative', width: '100%', height: '100%' }}
              />
            )}
          </div>

          <div className="absolute bottom-3 left-3 z-10 space-y-1.5 rounded-lg border border-slate-200 bg-white/95 p-3 text-xs shadow-lg backdrop-blur">
            <p className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-700">Layer Legend</p>
            <div className="flex items-center gap-2 text-slate-600">
              <span className="inline-block h-2.5 w-2.5 rounded-full bg-emerald-600" /> Rice
            </div>
            <div className="flex items-center gap-2 text-slate-600">
              <span className="inline-block h-2.5 w-2.5 rounded-full bg-rose-600" /> Non-rice
            </div>
          </div>

          {identifyEnabled ? (
            <div className="absolute left-3 top-3 z-10 rounded-md border border-blue-200 bg-blue-50/95 px-2 py-1 text-[10px] font-medium text-blue-700 shadow-sm backdrop-blur">
              Identify active — click a sample
            </div>
          ) : null}
        </div>

        {selectedFeature || clickCoordinate ? (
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
              <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={clearIdentity}>
                Clear
              </Button>
            </div>
            <div className="max-h-56 overflow-y-auto p-3">
              {selectedFeature ? (
                <div className="space-y-2">
                  <Badge variant="outline" className="border-blue-200 bg-blue-50 font-mono text-[10px] text-blue-700">
                    training_sample
                  </Badge>
                  <table className="w-full text-left text-xs">
                    <tbody>
                      {Object.entries(selectedFeature.properties || {})
                        .filter(([key]) => !['Shape_Leng', 'Shape_Area', 'geom', 'geometry', 'the_geom'].includes(key))
                        .map(([key, value]) => (
                          <tr key={key} className="border-b border-slate-50 last:border-0">
                            <th className="py-1 pr-3 align-top font-medium text-slate-500">{key}</th>
                            <td className="py-1 font-mono text-slate-800">{formatPropertyValue(value)}</td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="text-xs text-slate-500">No sample found at this location.</p>
              )}
            </div>
          </div>
        ) : null}

        <div className="grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-500 md:grid-cols-4">
          <div>
            <span className="text-slate-400">Basemap:</span>{' '}
            <span className="text-slate-800">
              {BASEMAP_OPTIONS.find((b) => b.id === basemapId)?.label || basemapId}
            </span>
          </div>
          <div>
            <span className="text-slate-400">Samples:</span>{' '}
            <span className="text-slate-800">
              {count}
              {riceCount != null || nonRiceCount != null
                ? ` · rice ${riceCount ?? 0} · non-rice ${nonRiceCount ?? 0}`
                : ''}
            </span>
          </div>
          <div>
            <span className="text-slate-400">Bali bounds:</span>{' '}
            <span className="text-slate-800">[{BALI_BBOX.map((n) => n.toFixed(4)).join(', ')}]</span>
          </div>
          <div className="min-w-0">
            <span className="text-slate-400">Source:</span>{' '}
            <Badge className="mt-1 max-w-full truncate border-blue-200 bg-blue-50 font-mono text-[10px] text-blue-700">
              {shapefilePath ? shapefilePath.split('/').pop() : 'geojson'}
            </Badge>
          </div>
        </div>
      </CardContent>
      </Card>
    </div>
  );
}
