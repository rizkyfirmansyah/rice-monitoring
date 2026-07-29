import { useMemo, useState } from 'react';
import { Alert } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import AccuracySummaryCards from '@/features/validation/components/AccuracySummaryCards';
import ClassMetricsTable from '@/features/validation/components/ClassMetricsTable';
import ConfusionMatrix from '@/features/validation/components/ConfusionMatrix';
import DistributionChart from '@/features/validation/components/DistributionChart';
import ErrorAnalysisChart from '@/features/validation/components/ErrorAnalysisChart';
import type { AccuracyJob, AccuracyStratifyBy, ValidationPoint } from '@/features/validation/types/validation.types';

type AccuracyTabProps = {
  points: ValidationPoint[];
  job: AccuracyJob | null;
  running: boolean;
  onRun: (payload: { sampleSize: number; stratifyBy: AccuracyStratifyBy }) => void;
};

const LABELS = ['FLOO', 'VEGE', 'GENE', 'HARV', 'FALL'];
const MIN_SAMPLE_SIZE = 100;

function clampSampleSize(value: number) {
  if (!Number.isFinite(value)) return MIN_SAMPLE_SIZE;
  return Math.max(MIN_SAMPLE_SIZE, Math.floor(value));
}

export default function AccuracyTab({ points, job, running, onRun }: AccuracyTabProps) {
  const [sampleSize, setSampleSize] = useState(5000);
  const [stratifyBy, setStratifyBy] = useState<AccuracyStratifyBy>('phenology_class');

  const trendData = useMemo(
    () => [
      { date: '2026-05-15', overallAccuracy: 0.84, kappa: 0.76 },
      { date: '2026-06-01', overallAccuracy: 0.85, kappa: 0.78 },
      { date: '2026-06-15', overallAccuracy: 0.86, kappa: 0.8 },
      { date: '2026-07-01', overallAccuracy: job?.result?.overallAccuracy ?? 0.87, kappa: job?.result?.kappa ?? 0.81 },
    ],
    [job?.result?.kappa, job?.result?.overallAccuracy],
  );

  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-3xl font-semibold">Accuracy</h3>
        <p className="text-slate-500">Run a phenology-stage classification check against reference labels.</p>
      </div>

      <Card className="border-slate-200 bg-white p-4 shadow-sm">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-[1fr_1fr_auto]">
          <div>
            <Label className="mb-1 block text-xs text-slate-500">Sample size</Label>
            <Input
              type="number"
              min={MIN_SAMPLE_SIZE}
              step={1}
              value={sampleSize}
              onChange={(e) => {
                const next = Number(e.target.value);
                setSampleSize(Number.isFinite(next) ? next : MIN_SAMPLE_SIZE);
              }}
              onBlur={() => setSampleSize((prev) => clampSampleSize(prev))}
              className="h-10"
            />
            <p className="mt-1 text-xs text-slate-400">Minimum {MIN_SAMPLE_SIZE}</p>
          </div>
          <div>
            <Label className="mb-1 block text-xs text-slate-500">Stratify by</Label>
            <Select value={stratifyBy} onValueChange={(v) => setStratifyBy(v as AccuracyStratifyBy)}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="phenology_class">Phenology Class</SelectItem>
                <SelectItem value="district">District</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <Button
            className="self-end bg-emerald-700 hover:bg-emerald-600"
            disabled={running}
            onClick={() => {
              const size = clampSampleSize(sampleSize);
              setSampleSize(size);
              onRun({ sampleSize: size, stratifyBy });
            }}
          >
            {running ? 'Running…' : 'Run Accuracy Assessment'}
          </Button>
        </div>
      </Card>

      {job ? (
        <Alert variant={job.status === 'failed' ? 'danger' : job.status === 'completed' ? 'success' : 'info'}>
          {job.jobId} · {job.status} · {job.pointsEvaluated.toLocaleString()} points evaluated
          {job.elapsedSeconds ? ` in ${job.elapsedSeconds}s` : ''}
          {job.step3Pipeline?.pipelineId ? ` · step-3 pipeline #${job.step3Pipeline.pipelineId}` : ''}
          {job.errorMessage ? ` · ${job.errorMessage}` : ''}
        </Alert>
      ) : null}

      {job?.result ? (
        <>
          <AccuracySummaryCards result={job.result} />
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            <ConfusionMatrix matrix={job.result.confusionMatrix} labels={LABELS} />
            <ClassMetricsTable metrics={job.result.classMetrics} />
          </div>
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            <DistributionChart points={points} />
            <ErrorAnalysisChart result={job.result} />
          </div>
          <Card className="border-slate-200 bg-white p-4 shadow-sm">
            <h4 className="mb-3 font-semibold">Accuracy trend</h4>
            <div className="h-72">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={trendData}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="date" />
                  <YAxis />
                  <Tooltip />
                  <Legend />
                  <Line type="monotone" dataKey="overallAccuracy" stroke="#0f766e" name="Overall Accuracy" />
                  <Line type="monotone" dataKey="kappa" stroke="#2563eb" name="Kappa" />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </Card>
        </>
      ) : null}
    </div>
  );
}
