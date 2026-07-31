import type { GenerateValidationSamplePayload, ValidationPoint } from '@/features/validation/types/validation.types';

export const VALIDATION_SAMPLE_SESSION_KEY = 'validation-sample-session';

const VALID_LAYERS = new Set<GenerateValidationSamplePayload['layer']>([
  'phenology_timeseries',
  'rice_mask',
  'classification',
]);

export type ValidationSampleSession = {
  sampleId: string;
  aoiId: string;
  year: number;
  collection?: string;
  sampleSize?: number;
  samplingMode?: GenerateValidationSamplePayload['samplingMode'];
  layer?: GenerateValidationSamplePayload['layer'];
  points: ValidationPoint[];
  savedAt: number;
};

export function loadValidationSampleSession(): ValidationSampleSession | null {
  try {
    const raw = sessionStorage.getItem(VALIDATION_SAMPLE_SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as ValidationSampleSession;
    if (!parsed?.sampleId || !Array.isArray(parsed.points) || !parsed.aoiId || !parsed.year) {
      return null;
    }
    if (parsed.layer && !VALID_LAYERS.has(parsed.layer)) {
      parsed.layer = 'phenology_timeseries';
    }
    return parsed;
  } catch {
    return null;
  }
}

export function saveValidationSampleSession(session: Omit<ValidationSampleSession, 'savedAt'>) {
  try {
    const payload: ValidationSampleSession = {
      ...session,
      savedAt: Date.now(),
    };
    sessionStorage.setItem(VALIDATION_SAMPLE_SESSION_KEY, JSON.stringify(payload));
  } catch {
    // Quota / private mode — ignore; in-memory state still works for the current mount.
  }
}

export function clearValidationSampleSession() {
  try {
    sessionStorage.removeItem(VALIDATION_SAMPLE_SESSION_KEY);
  } catch {
    // ignore
  }
}
