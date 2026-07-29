import { useMutation, useQuery } from '@tanstack/react-query';
import {
  createValidationSample,
  getValidationProfile,
  getValidationSample,
} from '@/features/validation/api/validation.api';
import type { GenerateValidationSamplePayload } from '@/features/validation/types/validation.types';

export function useGenerateValidationSample() {
  return useMutation({
    mutationFn: (payload: GenerateValidationSamplePayload) => createValidationSample(payload),
    retry: 1,
  });
}

export function useValidationSample(sampleId?: string | null) {
  return useQuery({
    queryKey: ['validation', 'sample', sampleId],
    queryFn: () => getValidationSample(sampleId as string),
    enabled: Boolean(sampleId),
    staleTime: 60 * 1000,
    retry: 1,
  });
}

export function useValidationProfiles(sampleId?: string | null, pointId?: string | null) {
  return useQuery({
    queryKey: ['validation', 'profile', sampleId, pointId],
    queryFn: () => getValidationProfile(pointId as string, sampleId as string),
    enabled: Boolean(sampleId && pointId),
    staleTime: 60 * 1000,
    retry: 1,
  });
}
