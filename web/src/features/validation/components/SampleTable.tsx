import { useMemo, useState } from 'react';
import {
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type SortingState,
} from '@tanstack/react-table';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { ValidationPoint } from '@/features/validation/types/validation.types';

type SampleTableProps = {
  points: ValidationPoint[];
  total: number;
  onSelectPoint?: (point: ValidationPoint) => void;
};

export default function SampleTable({ points, total, onSelectPoint }: SampleTableProps) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const [globalFilter, setGlobalFilter] = useState('');

  const columns = useMemo<ColumnDef<ValidationPoint>[]>(
    () => [
      { accessorKey: 'id', header: 'Point ID' },
      {
        accessorKey: 'lon',
        header: 'Longitude',
        cell: ({ row }) => row.original.lon.toFixed(4),
      },
      {
        accessorKey: 'lat',
        header: 'Latitude',
        cell: ({ row }) => row.original.lat.toFixed(4),
      },
      { accessorKey: 'referenceClass', header: 'Reference Class' },
    ],
    [],
  );

  const table = useReactTable({
    data: points,
    columns,
    state: { sorting, globalFilter },
    onSortingChange: setSorting,
    onGlobalFilterChange: setGlobalFilter,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    globalFilterFn: (row, _, value) => {
      const search = String(value || '').toLowerCase();
      return `${row.original.id} ${row.original.referenceClass}`.toLowerCase().includes(search);
    },
  });

  const exportCsv = () => {
    const rows = table.getFilteredRowModel().rows.map((row) => row.original);
    const csv = [
      'Point ID,Longitude,Latitude,Reference Class',
      ...rows.map((r) => `${r.id},${r.lon},${r.lat},${r.referenceClass}`),
    ].join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = 'validation_sample_points.csv';
    link.click();
    URL.revokeObjectURL(link.href);
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex flex-col gap-3 border-b border-slate-100 p-4 sm:flex-row sm:items-center sm:justify-between">
        <h3 className="text-xl font-semibold">Sampled points · {points.length} of {total} shown</h3>
        <div className="flex items-center gap-2">
          <Input
            value={globalFilter}
            onChange={(e) => setGlobalFilter(e.target.value)}
            placeholder="Search point ID"
            className="h-9 w-52"
          />
          <Button variant="outline" className="h-9" onClick={exportCsv}>
            CSV Export
          </Button>
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs uppercase text-slate-500">
            {table.getHeaderGroups().map((group) => (
              <tr key={group.id}>
                {group.headers.map((header) => (
                  <th key={header.id} className="px-4 py-2.5 font-semibold">
                    {flexRender(header.column.columnDef.header, header.getContext())}
                  </th>
                ))}
              </tr>
            ))}
          </thead>
          <tbody className="divide-y divide-slate-100">
            {table.getRowModel().rows.map((row) => (
              <tr
                key={row.id}
                className="cursor-pointer hover:bg-slate-50"
                onClick={() => onSelectPoint?.(row.original)}
              >
                {row.getVisibleCells().map((cell) => (
                  <td key={cell.id} className="px-4 py-2.5">
                    {flexRender(cell.column.columnDef.cell, cell.getContext())}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex items-center justify-between border-t border-slate-100 p-4 text-sm text-slate-500">
        <span>
          Page {table.getState().pagination.pageIndex + 1} of {table.getPageCount() || 1}
        </span>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={() => table.previousPage()} disabled={!table.getCanPreviousPage()}>
            Previous
          </Button>
          <Button variant="outline" size="sm" onClick={() => table.nextPage()} disabled={!table.getCanNextPage()}>
            Next
          </Button>
        </div>
      </div>
    </div>
  );
}
