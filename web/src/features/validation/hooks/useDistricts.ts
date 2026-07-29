import { useQuery } from '@tanstack/react-query';
import { fetchDistrictGeoJson, fetchDistricts } from '@/features/validation/api/districts.api';

export function useDistricts() {
  return useQuery({
    queryKey: ['districts'],
    queryFn: () => fetchDistricts(true),
    staleTime: 10 * 60 * 1000,
    retry: 1,
  });
}

export function useDistrictGeoJson(district?: string | null) {
  return useQuery({
    queryKey: ['districts', 'geojson', district],
    queryFn: () => fetchDistrictGeoJson(district as string),
    enabled: Boolean(district),
    staleTime: 10 * 60 * 1000,
    retry: 1,
  });
}
