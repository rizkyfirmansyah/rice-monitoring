import { API_BASE_URL } from '@/components/ConfigManager/utils';

const API_URL = API_BASE_URL || '';

export type DistrictRecord = {
  districts: string[];
  count: number;
  bbox?: [[number, number], [number, number]];
};

export async function fetchDistricts(includeBbox = false): Promise<DistrictRecord> {
  const params = includeBbox ? '?include_bbox=true' : '';
  const resp = await fetch(`${API_URL}/api/districts${params}`);
  if (!resp.ok) {
    throw new Error(`Failed to load districts (${resp.status})`);
  }
  return resp.json();
}

export async function fetchDistrictGeoJson(district: string): Promise<GeoJSON.FeatureCollection> {
  const resp = await fetch(
    `${API_URL}/api/districts/geojson?${new URLSearchParams({ district }).toString()}`,
  );
  if (!resp.ok) {
    throw new Error(`Failed to load district boundary (${resp.status})`);
  }
  return resp.json();
}

export async function fetchDistrictBbox(district: string): Promise<[[number, number], [number, number]] | null> {
  const resp = await fetch(
    `${API_URL}/api/districts?${new URLSearchParams({ districts: district, include_bbox: 'true' }).toString()}`,
  );
  if (!resp.ok) return null;
  const data = await resp.json();
  return Array.isArray(data?.bbox) && data.bbox.length === 2 ? data.bbox : null;
}
