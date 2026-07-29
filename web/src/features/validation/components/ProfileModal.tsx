import { useMemo, useState } from 'react';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type { ValidationPoint } from '@/features/validation/types/validation.types';

const SERIES_COLORS = {
  vh: '#0f766e',
  vv: '#0891b2',
  ndvi: '#65a30d',
  evi: '#f59e0b',
  lswi: '#6366f1',
};

type ProfileModalProps = {
  open: boolean;
  point: ValidationPoint | null;
  onOpenChange: (open: boolean) => void;
};

export default function ProfileModal({ open, point, onOpenChange }: ProfileModalProps) {
  const [activeSeries, setActiveSeries] = useState<Record<string, boolean>>({
    vh: true,
    vv: true,
    ndvi: true,
    evi: true,
    lswi: true,
  });
  const data = useMemo(() => {
    if (!point) return [];
    return point.profile.dates.map((date, i) => ({
      date,
      vh: point.profile.vh[i],
      vv: point.profile.vv[i],
      ndvi: point.profile.ndvi[i],
      evi: point.profile.evi?.[i] ?? null,
      lswi: point.profile.lswi[i],
    }));
  }, [point]);

  if (!point) return null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-5xl">
        <DialogHeader>
          <DialogTitle>Profile · {point.id}</DialogTitle>
        </DialogHeader>
        <div className="space-y-4">
          <div className="flex flex-wrap gap-2">
            {Object.entries(SERIES_COLORS).map(([key, color]) => (
              <Button
                key={key}
                size="sm"
                variant={activeSeries[key] ? 'default' : 'outline'}
                onClick={() => setActiveSeries((prev) => ({ ...prev, [key]: !prev[key] }))}
                style={activeSeries[key] ? { backgroundColor: color } : undefined}
              >
                {key.toUpperCase()}
              </Button>
            ))}
          </div>
          <div className="h-[360px]">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data}>
                <XAxis dataKey="date" />
                <YAxis />
                <Tooltip />
                {Object.entries(point.profile.stageMarkers || {}).map(([stage, marker]) =>
                  marker ? <ReferenceLine key={stage} x={marker} stroke="#94a3b8" strokeDasharray="4 4" label={stage} /> : null,
                )}
                {Object.entries(SERIES_COLORS).map(([key, color]) =>
                  activeSeries[key] ? (
                    <Line key={key} type="monotone" dataKey={key} stroke={color} dot={false} />
                  ) : null,
                )}
              </LineChart>
            </ResponsiveContainer>
          </div>

          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
              <p><span className="text-slate-500">Point ID:</span> {point.id}</p>
              <p><span className="text-slate-500">Longitude:</span> {point.lon}</p>
              <p><span className="text-slate-500">Latitude:</span> {point.lat}</p>
              <p><span className="text-slate-500">Collection:</span> S1 12d SG</p>
              <p><span className="text-slate-500">Year:</span> 2026</p>
              <p><span className="text-slate-500">Reference:</span> <Badge variant="outline">{point.referenceClass}</Badge></p>
              <p><span className="text-slate-500">Predicted:</span> <Badge variant="outline">{point.predictedClass || '-'}</Badge></p>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
