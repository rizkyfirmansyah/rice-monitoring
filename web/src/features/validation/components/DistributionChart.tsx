import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import type { ValidationPoint } from '@/features/validation/types/validation.types';

type DistributionChartProps = {
  points: ValidationPoint[];
};

export default function DistributionChart({ points }: DistributionChartProps) {
  const counts = points.reduce<Record<string, { reference: number; predicted: number }>>((acc, point) => {
    if (!acc[point.referenceClass]) acc[point.referenceClass] = { reference: 0, predicted: 0 };
    acc[point.referenceClass].reference += 1;
    const pred = point.predictedClass || point.referenceClass;
    if (!acc[pred]) acc[pred] = { reference: 0, predicted: 0 };
    acc[pred].predicted += 1;
    return acc;
  }, {});
  const data = Object.entries(counts).map(([klass, value]) => ({ className: klass, ...value }));

  return (
    <Card className="border-slate-200 bg-white shadow-sm">
      <CardHeader className="pb-2">
        <CardTitle>Class distribution</CardTitle>
      </CardHeader>
      <CardContent className="h-72">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data}>
            <CartesianGrid strokeDasharray="3 3" />
            <XAxis dataKey="className" />
            <YAxis />
            <Tooltip />
            <Legend />
            <Bar dataKey="reference" name="Reference" fill="#0f766e" />
            <Bar dataKey="predicted" name="Predicted" fill="#2563eb" />
          </BarChart>
        </ResponsiveContainer>
      </CardContent>
    </Card>
  );
}
