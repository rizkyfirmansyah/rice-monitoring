import { useMutation, useQuery } from '@tanstack/react-query';
import {
  getValidationJob,
  runValidationAccuracy,
} from '@/features/validation/api/validation.api';
import type { RunAccuracyPayload } from '@/features/validation/types/validation.types';

export function useRunAccuracyAssessment(
  sampleId?: string | null,
  aoiId?: string | null,
  year?: number | null,
) {
  return useMutation({
    mutationFn: (payload: RunAccuracyPayload) =>
      runValidationAccuracy({
        ...payload,
        sampleId: sampleId || undefined,
        aoiId: aoiId || undefined,
        year: year || undefined,
      }),
    retry: 1,
  });
}

export function useValidationJobStatus(jobId?: string | null) {
  return useQuery({
    queryKey: ['validation', 'accuracyJob', jobId],
    queryFn: () => getValidationJob(jobId as string),
    enabled: Boolean(jobId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      if (!status) return 2500;
      return status === 'completed' || status === 'failed' ? false : 2500;
    },
    retry: 1,
  });
}

export function useValidationAccuracy(
  sampleId?: string | null,
  aoiId?: string | null,
  year?: number | null,
) {
  return {
    runMutation: useRunAccuracyAssessment(sampleId, aoiId, year),
  };
}
