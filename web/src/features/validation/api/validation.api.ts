import { API_BASE_URL } from '@/components/ConfigManager/utils';
import type {
  AccuracyJob,
  GenerateValidationSamplePayload,
  PhenologyClass,
  RunAccuracyPayload,
  ValidationPoint,
  ValidationProject,
} from '@/features/validation/types/validation.types';

const API_URL = API_BASE_URL || '';

const CLASS_COLORS: Record<PhenologyClass, [number, number, number]> = {
  flooded: [52, 120, 246],
  vegetative: [34, 197, 94],
  generative: [132, 204, 22],
  harvest: [249, 115, 22],
  fallow: [120, 120, 120],
};

async function readJson(resp: Response) {
  const data = await resp.json().catch(() => null);
  if (!resp.ok) {
    const detail = data?.detail;
    const message = typeof detail === 'string' ? detail : `Request failed (${resp.status})`;
    throw new Error(message);
  }
  return data;
}

export function getClassColor(klass: PhenologyClass) {
  return CLASS_COLORS[klass];
}

export async function getValidationProjects(): Promise<ValidationProject[]> {
  const resp = await fetch(`${API_URL}/api/validation/projects`);
  const data = await readJson(resp);
  return Array.isArray(data?.projects) ? data.projects : [];
}

export async function createValidationSample(payload: GenerateValidationSamplePayload) {
  const resp = await fetch(`${API_URL}/api/validation/sample`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      aoiId: payload.aoiId,
      year: payload.year,
      collection: payload.collection,
      sampleSize: payload.sampleSize,
      samplingMode: payload.samplingMode,
      layer: payload.layer,
    }),
  });
  return readJson(resp);
}

export async function getValidationSample(sampleId: string) {
  const resp = await fetch(`${API_URL}/api/validation/sample/${encodeURIComponent(sampleId)}`);
  return readJson(resp);
}

export async function getValidationProfile(pointId: string, sampleId: string) {
  const qs = new URLSearchParams({ sample_id: sampleId });
  const resp = await fetch(
    `${API_URL}/api/validation/profile/${encodeURIComponent(pointId)}?${qs.toString()}`,
  );
  return readJson(resp);
}

export async function runValidationAccuracy(
  payload: RunAccuracyPayload & { sampleId?: string; aoiId?: string; year?: number },
) {
  const resp = await fetch(`${API_URL}/api/validation/accuracy`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      sampleSize: payload.sampleSize,
      stratifyBy: payload.stratifyBy,
      sampleId: payload.sampleId,
      aoiId: payload.aoiId,
      year: payload.year,
    }),
  });
  return readJson(resp);
}

export async function getValidationJob(jobId: string): Promise<AccuracyJob> {
  const resp = await fetch(`${API_URL}/api/validation/job/${encodeURIComponent(jobId)}`);
  const data = await readJson(resp);
  return {
    jobId: data.jobId,
    status: data.status,
    elapsedSeconds: data.elapsedSeconds ?? 0,
    pointsEvaluated: data.pointsEvaluated ?? 0,
    result: data.result,
    errorMessage: data.errorMessage,
    step3Pipeline: data.step3Pipeline,
  };
}

export function normalizeValidationPoints(raw: unknown[]): ValidationPoint[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((item: any) => ({
    id: String(item.id),
    lon: Number(item.lon),
    lat: Number(item.lat),
    referenceClass: item.referenceClass,
    predictedClass: item.predictedClass,
    profile: item.profile,
  }));
}
