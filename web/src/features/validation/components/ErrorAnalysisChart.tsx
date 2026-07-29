import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import type { AccuracyResult } from '@/features/validation/types/validation.types';

const SHORT_LABELS = ['Flooded', 'Vegetative', 'Generative', 'Harvest', 'Fallow'];

type ErrorAnalysisChartProps = {
  result: AccuracyResult;
};

export default function ErrorAnalysisChart({ result }: ErrorAnalysisChartProps) {
  const total = result.sampleSize || 1;
  const pairs: Array<{ pair: string; count: number; percentage: number }> = [];
  result.confusionMatrix.forEach((row, actualIdx) => {
    row.forEach((count, predIdx) => {
      if (actualIdx === predIdx || count === 0) return;
      pairs.push({
        pair: `${SHORT_LABELS[actualIdx]} -> ${SHORT_LABELS[predIdx]}`,
        count,
        percentage: (count / total) * 100,
      });
    });
  });
  const top = pairs.sort((a, b) => b.count - a.count).slice(0, 5);

  return (
    <Card className="border-slate-200 bg-white shadow-sm">
      <CardHeader className="pb-2">
        <CardTitle>Error analysis</CardTitle>
      </CardHeader>
      <CardContent className="space-y-2">
        {top.length === 0 ? (
          <p className="text-sm text-slate-500">No confusion errors detected.</p>
        ) : (
          top.map((item) => (
            <div key={item.pair} className="flex items-center justify-between rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-sm">
              <p className="font-medium">{item.pair}</p>
              <p className="text-slate-600">
                {item.count} ({item.percentage.toFixed(2)}%)
              </p>
            </div>
          ))
        )}
      </CardContent>
    </Card>
  );
}
