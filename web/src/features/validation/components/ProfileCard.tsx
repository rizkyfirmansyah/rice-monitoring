import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis, ReferenceLine } from 'recharts';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import type { PhenologyClass, ValidationPoint } from '@/features/validation/types/validation.types';
import { getClassColor } from '@/features/validation/api/validation.api';

type ProfileCardProps = {
  point: ValidationPoint;
  onViewFullChart: (point: ValidationPoint) => void;
};

function toSeries(point: ValidationPoint) {
  return point.profile.dates.map((date, i) => ({
    date: date.slice(5, 10),
    rawDate: date,
    vh: point.profile.vh[i],
    vv: point.profile.vv[i],
    ndvi: point.profile.ndvi[i],
    lswi: point.profile.lswi[i],
  }));
}

function badgeClass(klass: PhenologyClass) {
  const [r, g, b] = getClassColor(klass);
  return { backgroundColor: `rgba(${r},${g},${b},0.16)`, color: `rgb(${Math.max(0, r - 20)},${Math.max(0, g - 40)},${Math.max(0, b - 40)})` };
}

export default function ProfileCard({ point, onViewFullChart }: ProfileCardProps) {
  const data = toSeries(point);
  const markers = point.profile.stageMarkers || {};

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3 shadow-sm">
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="font-mono text-xl">{point.id}</span>
        <Badge style={badgeClass(point.referenceClass)}>{point.referenceClass}</Badge>
      </div>
      <div className="h-24">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data}>
            <XAxis dataKey="date" hide />
            <YAxis hide domain={['auto', 'auto']} />
            <Tooltip />
            {Object.values(markers).map((marker) => (
              marker ? <ReferenceLine key={marker} x={marker.slice(5, 10)} strokeDasharray="4 4" stroke="#cbd5e1" /> : null
            ))}
            <Line type="monotone" dataKey="vh" stroke="#0f766e" strokeWidth={1.5} dot={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <div className="mt-2 flex items-end justify-between text-sm text-slate-500">
        <span>VH · 12d SG · 2026</span>
        <Button variant="link" className="h-auto p-0 text-emerald-700" onClick={() => onViewFullChart(point)}>
          View full chart
        </Button>
      </div>
    </div>
  );
}
