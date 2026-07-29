import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';

type ConfusionMatrixProps = {
  matrix: number[][];
  labels: string[];
};

function maxValue(matrix: number[][]) {
  return matrix.reduce((m, row) => Math.max(m, ...row), 0) || 1;
}

export default function ConfusionMatrix({ matrix, labels }: ConfusionMatrixProps) {
  const max = maxValue(matrix);
  return (
    <Card className="border-slate-200 bg-white shadow-sm">
      <CardHeader className="pb-2">
        <CardTitle>Confusion matrix</CardTitle>
      </CardHeader>
      <CardContent>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[420px] text-center text-sm">
            <thead>
              <tr>
                <th className="px-2 py-2 text-left text-xs text-slate-500">Actual \ Pred</th>
                {labels.map((label) => (
                  <th key={label} className="px-2 py-2 text-xs text-slate-500">{label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {matrix.map((row, i) => (
                <tr key={labels[i]}>
                  <td className="px-2 py-2 text-left text-xs font-semibold text-slate-500">{labels[i]}</td>
                  {row.map((cell, j) => {
                    const alpha = Math.max(0.08, cell / max);
                    return (
                      <td
                        key={`${i}-${j}`}
                        title={`Actual: ${labels[i]} | Predicted: ${labels[j]} | Count: ${cell}`}
                        className="rounded-md border border-white px-2 py-2 font-semibold"
                        style={{ background: `rgba(6, 95, 70, ${alpha})`, color: alpha > 0.5 ? '#f8fafc' : '#0f172a' }}
                      >
                        {cell}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </CardContent>
    </Card>
  );
}
