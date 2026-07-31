import { useCallback, useMemo } from 'react';
import { GeoJsonLayer, ScatterplotLayer } from '@deck.gl/layers';
import type { Layer, PickingInfo } from '@deck.gl/core';
import { Loader2 } from 'lucide-react';
import DeckGLMapViewer, { type MapLegendItem, type TemporaryMapOverlay } from '@/components/DeckGLMapViewer';
import { API_BASE_URL } from '@/components/ConfigManager/utils';
import type { ValidationPoint } from '@/features/validation/types/validation.types';
import { getClassColor } from '@/features/validation/api/validation.api';
import { useDistrictGeoJson } from '@/features/validation/hooks/useDistricts';

type AOIMapProps = {
  aoiName: string;
  year?: number;
  points: ValidationPoint[];
  onSelectPoint?: (pointId: string) => void;
};

const SAMPLE_LEGEND: MapLegendItem[] = [
  { color: 'bg-blue-500', label: 'Flooded' },
  { color: 'bg-emerald-500', label: 'Vegetative' },
  { color: 'bg-lime-500', label: 'Generative' },
  { color: 'bg-orange-500', label: 'Harvest' },
  { color: 'bg-slate-400', label: 'Fallow' },
];

function featureCollectionBounds(
  data: GeoJSON.FeatureCollection | undefined | null,
): [number, number, number, number] | null {
  if (!data?.features?.length) return null;
  let minLon = Infinity;
  let minLat = Infinity;
  let maxLon = -Infinity;
  let maxLat = -Infinity;
  for (const feature of data.features) {
    const geom = feature.geometry;
    if (!geom || geom.type === 'GeometryCollection') continue;
    const coords =
      geom.type === 'Polygon'
        ? geom.coordinates.flat(1)
        : geom.type === 'MultiPolygon'
          ? geom.coordinates.flat(2)
          : geom.type === 'LineString'
            ? geom.coordinates
            : geom.type === 'MultiLineString'
              ? geom.coordinates.flat(1)
              : geom.type === 'Point'
                ? [geom.coordinates]
                : geom.type === 'MultiPoint'
                  ? geom.coordinates
                  : [];
    for (const pair of coords as [number, number][]) {
      const [lon, lat] = pair;
      minLon = Math.min(minLon, lon);
      minLat = Math.min(minLat, lat);
      maxLon = Math.max(maxLon, lon);
      maxLat = Math.max(maxLat, lat);
    }
  }
  if (!Number.isFinite(minLon)) return null;
  return [minLon, minLat, maxLon, maxLat];
}

export default function AOIMap({ aoiName, year, points, onSelectPoint }: AOIMapProps) {
  const geoQuery = useDistrictGeoJson(aoiName || null);

  const fitBounds = useMemo(() => featureCollectionBounds(geoQuery.data), [geoQuery.data]);

  const extraDeckLayers = useMemo((): Layer[] => {
    if (!geoQuery.data?.features?.length) return [];
    return [
      new GeoJsonLayer({
        id: 'validation-aoi',
        data: geoQuery.data,
        stroked: true,
        filled: true,
        pickable: false,
        getFillColor: [0, 128, 96, 20],
        getLineColor: [0, 128, 96, 255],
        lineWidthMinPixels: 2,
      }),
    ];
  }, [geoQuery.data]);

  const temporaryOverlays = useMemo((): TemporaryMapOverlay[] => {
    if (!points.length) return [];
    return [
      {
        id: 'validation-sample-overlay',
        label: `Validation sample · ${points.length} pts`,
        subtitle: 'Session overlay · not published to GeoServer',
        defaultVisible: true,
        layers: [
          new ScatterplotLayer({
            id: 'validation-samples',
            data: points,
            pickable: true,
            radiusMinPixels: 6,
            radiusMaxPixels: 6,
            getPosition: (d: ValidationPoint) => [d.lon, d.lat],
            getFillColor: (d: ValidationPoint) => [...getClassColor(d.referenceClass), 220],
            getLineColor: [255, 255, 255, 255],
            lineWidthMinPixels: 1,
          }),
        ],
      },
    ];
  }, [points]);

  const handleMapClick = useCallback(
    (info: PickingInfo) => {
      const point = info.object as ValidationPoint | undefined;
      if (info.layer?.id === 'validation-samples' && point?.id && onSelectPoint) {
        onSelectPoint(point.id);
        return true;
      }
      return false;
    },
    [onSelectPoint],
  );

  const getTooltip = useCallback((info: PickingInfo) => {
    const point = info.object as ValidationPoint | undefined;
    if (info.layer?.id !== 'validation-samples' || !point) return null;
    return {
      text: `${point.id}\n${point.referenceClass}\n${point.lon.toFixed(4)}, ${point.lat.toFixed(4)}`,
    };
  }, []);

  const description = [
    aoiName || 'Select AOI above',
    year ? String(year) : null,
    points.length ? `sample · ${points.length} pts` : 'WMS overlays',
  ]
    .filter(Boolean)
    .join(' · ');

  return (
    <div className="space-y-2">
      {!aoiName ? (
        <p className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-500">
          Select an AOI from the header to load the district boundary.
        </p>
      ) : null}
      {aoiName && geoQuery.isLoading ? (
        <p className="flex items-center gap-2 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-500">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          Loading district boundary for {aoiName}…
        </p>
      ) : null}
      {aoiName && geoQuery.isError ? (
        <p className="rounded-md border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          Failed to load district boundary for {aoiName}.
        </p>
      ) : null}

      <DeckGLMapViewer
        title="Area of interest"
        description={description}
        workspace="rice_monitoring"
        apiBaseUrl={API_BASE_URL || ''}
        syncFromGeoserver
        showDownload={false}
        showStatusBar={false}
        mapHeightClassName="h-[420px]"
        fitBounds={fitBounds}
        extraDeckLayers={extraDeckLayers}
        temporaryOverlays={temporaryOverlays}
        onMapClick={handleMapClick}
        getTooltip={getTooltip}
        legendItems={points.length > 0 ? SAMPLE_LEGEND : undefined}
      />
    </div>
  );
}
