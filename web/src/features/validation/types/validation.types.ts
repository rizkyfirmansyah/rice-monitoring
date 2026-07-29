export type PhenologyClass =
  | 'flooded'
  | 'vegetative'
  | 'generative'
  | 'harvest'
  | 'fallow';

export interface ValidationSeriesProfile {
  dates: string[];
  vh: number[];
  vv: number[];
  ndvi: number[];
  evi?: number[];
  lswi: number[];
  stageMarkers?: Partial<Record<'SOF' | 'P1' | 'P2' | 'P3' | 'EOF', string>>;
}

export interface ValidationPoint {
  id: string;
  lon: number;
  lat: number;
  referenceClass: PhenologyClass;
  predictedClass?: PhenologyClass;
  profile: ValidationSeriesProfile;
}

export interface ClassMetric {
  className: string;
  precision: number;
  recall: number;
  f1: number;
  support: number;
}

export interface AccuracyResult {
  overallAccuracy: number;
  precision: number;
  recall: number;
  f1: number;
  kappa: number;
  sampleSize: number;
  confusionMatrix: number[][];
  classMetrics: ClassMetric[];
}

export interface ValidationProject {
  id: string;
  name: string;
  years: number[];
  collections: string[];
  version: string;
  generatedAt: string;
}

export type SamplingMode = 'random' | 'stratified' | 'equal_class_allocation';

export interface GenerateValidationSamplePayload {
  aoiId: string;
  year: number;
  collection: string;
  sampleSize: number;
  samplingMode: SamplingMode;
  layer: 'phenology_timeseries' | 'rice_mask' | 'classification';
}

export type AccuracyStratifyBy =
  | 'phenology_class'
  | 'district';

export interface RunAccuracyPayload {
  sampleSize: number;
  stratifyBy: AccuracyStratifyBy;
}

export interface AccuracyJob {
  jobId: string;
  status: 'pending' | 'running' | 'completed' | 'failed';
  elapsedSeconds: number;
  pointsEvaluated: number;
  result?: AccuracyResult;
  errorMessage?: string;
  step3Pipeline?: {
    pipelineId?: number;
    status?: string;
    step3JobId?: number;
    completedAt?: string;
  } | null;
}
