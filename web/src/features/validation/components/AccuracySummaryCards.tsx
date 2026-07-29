import { Card } from '@/components/ui/card';
import type { AccuracyResult } from '@/features/validation/types/validation.types';

type AccuracySummaryCardsProps = {
  result: AccuracyResult;
};

export default function AccuracySummaryCards({ result }: AccuracySummaryCardsProps) {
  const cards = [
    { label: 'Overall accuracy', value: `${(result.overallAccuracy * 100).toFixed(1)}%` },
    { label: 'Kappa', value: result.kappa.toFixed(2) },
    { label: 'Points evaluated', value: result.sampleSize.toLocaleString() },
    { label: 'Classes', value: String(result.classMetrics.length) },
  ];
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {cards.map((item) => (
        <Card key={item.label} className="border-slate-200 bg-slate-50 p-4 shadow-none">
          <p className="text-sm text-slate-500">{item.label}</p>
          <p className="text-4xl font-bold text-slate-900">{item.value}</p>
        </Card>
      ))}
    </div>
  );
}
