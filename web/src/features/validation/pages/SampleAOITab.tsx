import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import AOIMap from '@/features/validation/components/AOIMap';
import SampleTable from '@/features/validation/components/SampleTable';
import type { GenerateValidationSamplePayload, ValidationPoint } from '@/features/validation/types/validation.types';

type SampleAOITabProps = {
  aoiName: string;
  year: number;
  samplePayload: GenerateValidationSamplePayload;
  points: ValidationPoint[];
  totalSampleSize: number;
  progress: number;
  generating: boolean;
  onPayloadChange: (payload: GenerateValidationSamplePayload) => void;
  onGenerate: () => void;
  onSelectPoint: (point: ValidationPoint) => void;
};

const MIN_SAMPLE_SIZE = 100;
const MODE_OPTIONS = [
  { value: 'random', label: 'Random' },
  { value: 'stratified', label: 'Stratified by Class' },
  { value: 'equal_class_allocation', label: 'Equal Class Allocation' },
] as const;
const LAYER_OPTIONS = ['phenology_timeseries', 'rice_mask', 'classification'] as const;

function clampSampleSize(value: number) {
  if (!Number.isFinite(value)) return MIN_SAMPLE_SIZE;
  return Math.max(MIN_SAMPLE_SIZE, Math.floor(value));
}

export default function SampleAOITab({
  aoiName,
  year,
  samplePayload,
  points,
  totalSampleSize,
  progress,
  generating,
  onPayloadChange,
  onGenerate,
  onSelectPoint,
}: SampleAOITabProps) {
  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-3xl font-semibold">Sample &amp; AOI</h3>
        <p className="text-slate-500">
          Use the header AOI and Year selectors, then generate a random pixel sample for profile inspection.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-4">
        <div className="xl:col-span-3">
          <AOIMap
            aoiName={aoiName}
            year={year}
            points={points.slice(0, 2500)}
            onSelectPoint={(pointId) => {
              const selected = points.find((point) => point.id === pointId);
              if (selected) onSelectPoint(selected);
            }}
          />
        </div>
        <Card className="border-slate-200 bg-white shadow-sm">
          <CardHeader className="pb-3">
            <CardTitle className="text-xl">Sample parameters</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div>
              <Label className="mb-1 block text-xs text-slate-500">Sample size</Label>
              <Input
                type="number"
                min={MIN_SAMPLE_SIZE}
                step={1}
                value={samplePayload.sampleSize}
                onChange={(e) => {
                  const next = Number(e.target.value);
                  onPayloadChange({
                    ...samplePayload,
                    sampleSize: Number.isFinite(next) ? next : MIN_SAMPLE_SIZE,
                  });
                }}
                onBlur={() => {
                  onPayloadChange({
                    ...samplePayload,
                    sampleSize: clampSampleSize(samplePayload.sampleSize),
                  });
                }}
                className="h-10"
              />
              <p className="mt-1 text-xs text-slate-400">Minimum {MIN_SAMPLE_SIZE}</p>
            </div>
            <div>
              <Label className="mb-1 block text-xs text-slate-500">Sampling mode</Label>
              <Select
                value={samplePayload.samplingMode}
                onValueChange={(value) => onPayloadChange({ ...samplePayload, samplingMode: value as any })}
              >
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  {MODE_OPTIONS.map((mode) => (
                    <SelectItem key={mode.value} value={mode.value}>
                      {mode.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label className="mb-1 block text-xs text-slate-500">Layer</Label>
              <Select
                value={samplePayload.layer}
                onValueChange={(value) => onPayloadChange({ ...samplePayload, layer: value as any })}
              >
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  {LAYER_OPTIONS.map((layer) => (
                    <SelectItem key={layer} value={layer}>
                      {layer}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <Button
              className="w-full bg-emerald-700 hover:bg-emerald-600"
              onClick={() => {
                onPayloadChange({
                  ...samplePayload,
                  sampleSize: clampSampleSize(samplePayload.sampleSize),
                });
                onGenerate();
              }}
              disabled={generating || !aoiName}
            >
              {generating ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
              Generate Sample
            </Button>
            {generating || progress > 0 ? (
              <div className="space-y-1">
                <div className="h-2 overflow-hidden rounded-full bg-slate-100">
                  <div className="h-full bg-emerald-600 transition-all" style={{ width: `${progress}%` }} />
                </div>
                <p className="text-xs text-slate-500">Progress {progress}%</p>
              </div>
            ) : null}
          </CardContent>
        </Card>
      </div>

      <SampleTable points={points.slice(0, 8)} total={totalSampleSize} onSelectPoint={onSelectPoint} />
    </div>
  );
}
