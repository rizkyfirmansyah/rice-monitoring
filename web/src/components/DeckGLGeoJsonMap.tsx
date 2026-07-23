import React, { useEffect, useMemo, useState } from 'react';
import DeckGL from '@deck.gl/react';
import { GeoJsonLayer, BitmapLayer } from '@deck.gl/layers';
import { TileLayer } from '@deck.gl/geo-layers';
import type { MapViewState, PickingInfo } from '@deck.gl/core';

type GeoJson = GeoJSON.FeatureCollection | GeoJSON.Feature | null | undefined;

type DeckGLGeoJsonMapProps = {
  geojson?: GeoJson;
  height?: number | string;
  className?: string;
};

const DEFAULT_VIEW: MapViewState = {
  longitude: 115.1889,
  latitude: -8.4095,
  zoom: 9,
  pitch: 0,
  bearing: 0,
};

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
  if (lv === 1) return [22, 163, 74, 160];
  if (lv === 0) return [220, 38, 38, 160];
  return [37, 99, 235, 160];
}

function computeViewFromGeojson(geojson: GeoJson): MapViewState | null {
  if (!geojson) return null;
  const features =
    geojson.type === 'FeatureCollection'
      ? geojson.features
      : geojson.type === 'Feature'
        ? [geojson]
        : [];
  let minLon = Infinity;
  let minLat = Infinity;
  let maxLon = -Infinity;
  let maxLat = -Infinity;

  const visit = (coords: unknown): void => {
    if (!Array.isArray(coords)) return;
    if (typeof coords[0] === 'number' && typeof coords[1] === 'number') {
      const lon = coords[0] as number;
      const lat = coords[1] as number;
      minLon = Math.min(minLon, lon);
      maxLon = Math.max(maxLon, lon);
      minLat = Math.min(minLat, lat);
      maxLat = Math.max(maxLat, lat);
      return;
    }
    for (const c of coords) visit(c);
  };

  for (const f of features) {
    if (f?.geometry && 'coordinates' in f.geometry) visit(f.geometry.coordinates);
  }

  if (!Number.isFinite(minLon)) return null;
  const longitude = (minLon + maxLon) / 2;
  const latitude = (minLat + maxLat) / 2;
  const lonSpan = Math.max(0.01, maxLon - minLon);
  const latSpan = Math.max(0.01, maxLat - minLat);
  const zoom = Math.max(5, Math.min(14, Math.floor(8 - Math.log2(Math.max(lonSpan, latSpan)))));
  return { longitude, latitude, zoom, pitch: 0, bearing: 0 };
}

export default function DeckGLGeoJsonMap({
  geojson,
  height = 420,
  className,
}: DeckGLGeoJsonMapProps) {
  const [viewState, setViewState] = useState<MapViewState>(DEFAULT_VIEW);
  const [hoverInfo, setHoverInfo] = useState<PickingInfo | null>(null);

  useEffect(() => {
    const next = computeViewFromGeojson(geojson);
    if (next) setViewState(next);
  }, [geojson]);

  const layers = useMemo(() => {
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
    });

    return [osm, geo];
  }, [geojson]);

  return (
    <div className={className} style={{ position: 'relative', height, width: '100%' }}>
      <DeckGL
        controller
        viewState={viewState}
        onViewStateChange={({ viewState: next }) => setViewState(next as MapViewState)}
        layers={layers}
        onHover={(info) => setHoverInfo(info.object ? info : null)}
        style={{ position: 'relative', width: '100%', height: '100%' }}
      />
      <div className="pointer-events-none absolute bottom-3 left-3 rounded-md border border-slate-200 bg-white/95 px-2 py-1.5 text-[11px] shadow">
        <div className="mb-1 font-semibold text-slate-700">Legend</div>
        <div className="flex items-center gap-2 text-slate-600">
          <span className="inline-block h-2.5 w-2.5 rounded-full bg-emerald-600" /> Rice
        </div>
        <div className="flex items-center gap-2 text-slate-600">
          <span className="inline-block h-2.5 w-2.5 rounded-full bg-rose-600" /> Non-rice
        </div>
      </div>
      {hoverInfo?.object ? (
        <div
          className="pointer-events-none absolute z-10 max-w-xs rounded-md border border-slate-200 bg-white p-2 text-[11px] shadow-lg"
          style={{ left: hoverInfo.x + 12, top: hoverInfo.y + 12 }}
        >
          <div className="mb-1 font-semibold text-slate-800">Feature</div>
          {Object.entries((hoverInfo.object as GeoJSON.Feature).properties || {})
            .filter(([k]) => !['Shape_Leng', 'Shape_Area'].includes(k))
            .slice(0, 8)
            .map(([k, v]) => (
              <div key={k} className="flex gap-2 text-slate-600">
                <span className="font-medium text-slate-500">{k}</span>
                <span>{String(v ?? '—')}</span>
              </div>
            ))}
        </div>
      ) : null}
    </div>
  );
}
