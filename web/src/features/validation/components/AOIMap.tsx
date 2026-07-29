import { useEffect, useMemo, useState } from 'react';
import DeckGL from '@deck.gl/react';
import { GeoJsonLayer, ScatterplotLayer, BitmapLayer } from '@deck.gl/layers';
import { TileLayer } from '@deck.gl/geo-layers';
import { MapView } from '@deck.gl/core';
import type { MapViewState, PickingInfo } from '@deck.gl/core';
import { Loader2 } from 'lucide-react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import type { ValidationPoint } from '@/features/validation/types/validation.types';
import { getClassColor } from '@/features/validation/api/validation.api';
import { useDistrictGeoJson } from '@/features/validation/hooks/useDistricts';
import { BALI_BBOX } from '@/components/DeckGLMapViewer';

type AOIMapProps = {
  aoiName: string;
  year?: number;
  points: ValidationPoint[];
  onSelectPoint?: (pointId: string) => void;
};

const mapView = new MapView({ id: 'validation-map' });
const BALI_MAX_BOUNDS: [[number, number], [number, number]] = [
  [BALI_BBOX[0], BALI_BBOX[1]],
  [BALI_BBOX[2], BALI_BBOX[3]],
];

function bboxToViewState(bbox: [[number, number], [number, number]]): MapViewState {
  const [[minLon, minLat], [maxLon, maxLat]] = bbox;
  const longitude = (minLon + maxLon) / 2;
  const latitude = (minLat + maxLat) / 2;
  const lonSpan = Math.max(0.01, maxLon - minLon);
  const latSpan = Math.max(0.01, maxLat - minLat);
  const zoom = Math.max(8, Math.min(13, Math.floor(10 - Math.log2(Math.max(lonSpan, latSpan)))));
  return { longitude, latitude, zoom, pitch: 0, bearing: 0 };
}

function createBasemapLayer() {
  return new TileLayer({
    id: 'validation-osm',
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
}

export default function AOIMap({ aoiName, year, points, onSelectPoint }: AOIMapProps) {
  const geoQuery = useDistrictGeoJson(aoiName || null);
  const [viewState, setViewState] = useState<MapViewState>(
    bboxToViewState([
      [BALI_BBOX[0], BALI_BBOX[1]],
      [BALI_BBOX[2], BALI_BBOX[3]],
    ]),
  );

  useEffect(() => {
    if (!geoQuery.data?.features?.length) return;
    let minLon = Infinity;
    let minLat = Infinity;
    let maxLon = -Infinity;
    let maxLat = -Infinity;
    for (const feature of geoQuery.data.features) {
      const geom = feature.geometry;
      if (!geom) continue;
      const coords =
        geom.type === 'Polygon'
          ? geom.coordinates.flat(1)
          : geom.type === 'MultiPolygon'
            ? geom.coordinates.flat(2)
            : [];
      for (const [lon, lat] of coords as [number, number][]) {
        minLon = Math.min(minLon, lon);
        minLat = Math.min(minLat, lat);
        maxLon = Math.max(maxLon, lon);
        maxLat = Math.max(maxLat, lat);
      }
    }
    if (Number.isFinite(minLon)) {
      setViewState(
        bboxToViewState([
          [minLon, minLat],
          [maxLon, maxLat],
        ]),
      );
    }
  }, [geoQuery.data, aoiName]);

  const layers = useMemo(() => {
    const basemap = createBasemapLayer();
    const aoiLayer = new GeoJsonLayer({
      id: 'validation-aoi',
      data: geoQuery.data || { type: 'FeatureCollection', features: [] },
      stroked: true,
      filled: true,
      pickable: false,
      getFillColor: [0, 128, 96, 20],
      getLineColor: [0, 128, 96, 255],
      lineWidthMinPixels: 2,
    });
    const sampleLayer = new ScatterplotLayer({
      id: 'validation-samples',
      data: points,
      pickable: true,
      radiusMinPixels: 6,
      radiusMaxPixels: 6,
      getPosition: (d: ValidationPoint) => [d.lon, d.lat],
      getFillColor: (d: ValidationPoint) => [...getClassColor(d.referenceClass), 220],
      getLineColor: [255, 255, 255, 255],
      lineWidthMinPixels: 1,
      onClick: (info: PickingInfo<ValidationPoint>) => {
        if (info.object?.id && onSelectPoint) onSelectPoint(info.object.id);
      },
    });
    return [basemap, aoiLayer, sampleLayer];
  }, [geoQuery.data, onSelectPoint, points]);

  return (
    <Card className="border-slate-200 bg-white shadow-sm">
      <CardHeader className="pb-3">
        <CardTitle className="text-xl">Area of interest</CardTitle>
        <p className="text-sm text-slate-500">
          {aoiName || 'Select AOI above'}
          {year ? ` · ${year}` : ''} · rice mask
        </p>
      </CardHeader>
      <CardContent>
        <div className="relative h-[370px] overflow-hidden rounded-lg border border-slate-200 bg-slate-100">
          {!aoiName ? (
            <div className="absolute inset-0 z-10 flex items-center justify-center text-sm text-slate-500">
              Select an AOI from the header to load the district boundary.
            </div>
          ) : geoQuery.isLoading ? (
            <div className="absolute inset-0 z-10 flex items-center justify-center bg-white/70 text-sm text-slate-500">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              Loading district boundary...
            </div>
          ) : geoQuery.isError ? (
            <div className="absolute inset-0 z-10 flex items-center justify-center text-sm text-rose-600">
              Failed to load district boundary for {aoiName}.
            </div>
          ) : null}
          {aoiName ? (
            <DeckGL
              views={mapView}
              viewState={viewState}
              controller={{ dragRotate: false, maxBounds: BALI_MAX_BOUNDS }}
              onViewStateChange={({ viewState: next }) => setViewState(next as MapViewState)}
              layers={layers}
              getTooltip={(info: PickingInfo<ValidationPoint>) =>
                info.object
                  ? {
                      text: `${info.object.id}\n${info.object.referenceClass}\n${info.object.lon.toFixed(4)}, ${info.object.lat.toFixed(4)}`,
                    }
                  : null
              }
              style={{ position: 'relative', width: '100%', height: '100%' }}
            />
          ) : null}
        </div>
      </CardContent>
    </Card>
  );
}
