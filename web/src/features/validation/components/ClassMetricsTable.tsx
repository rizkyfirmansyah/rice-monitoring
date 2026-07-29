import { useMemo } from 'react';
import {
  flexRender,
  getCoreRowModel,
  useReactTable,
  type ColumnDef,
} from '@tanstack/react-table';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import type { ClassMetric } from '@/features/validation/types/validation.types';

type ClassMetricsTableProps = {
  metrics: ClassMetric[];
};

export default function ClassMetricsTable({ metrics }: ClassMetricsTableProps) {
  const columns = useMemo<ColumnDef<ClassMetric>[]>(
    () => [
      { accessorKey: 'className', header: 'Class' },
      { accessorKey: 'precision', header: 'Precision', cell: ({ row }) => row.original.precision.toFixed(2) },
      { accessorKey: 'recall', header: 'Recall', cell: ({ row }) => row.original.recall.toFixed(2) },
      { accessorKey: 'f1', header: 'F1', cell: ({ row }) => row.original.f1.toFixed(2) },
      { accessorKey: 'support', header: 'Support' },
    ],
    [],
  );

  const table = useReactTable({
    data: metrics,
    columns,
    getCoreRowModel: getCoreRowModel(),
  });

  return (
    <Card className="border-slate-200 bg-white shadow-sm">
      <CardHeader className="pb-2">
        <CardTitle>Per-class metrics</CardTitle>
      </CardHeader>
      <CardContent className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-left text-xs uppercase text-slate-500">
            {table.getHeaderGroups().map((group) => (
              <tr key={group.id}>
                {group.headers.map((header) => (
                  <th key={header.id} className="py-2">{flexRender(header.column.columnDef.header, header.getContext())}</th>
                ))}
              </tr>
            ))}
          </thead>
          <tbody className="divide-y divide-slate-100">
            {table.getRowModel().rows.map((row) => (
              <tr key={row.id}>
                {row.getVisibleCells().map((cell) => (
                  <td key={cell.id} className="py-2">{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </CardContent>
    </Card>
  );
}
