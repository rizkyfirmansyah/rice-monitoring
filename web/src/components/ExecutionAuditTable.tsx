import React, { useMemo, useState } from 'react';
import {
  flexRender,
  getCoreRowModel,
  getExpandedRowModel,
  getPaginationRowModel,
  useReactTable,
  type ColumnDef,
  type ExpandedState,
  type Row,
} from '@tanstack/react-table';
import { Ban, ChevronDown, ChevronRight, Eye, Maximize2, Minimize2, RefreshCw, Terminal } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { cn } from '@/lib/utils';
import { formatDateTimeWithTZ } from '@/components/ConfigManager/utils';
import { Activity } from 'lucide-react';

export type PipelineAuditRow = {
  id: number | string;
  pipeline_name?: string;
  status?: string;
  created_at?: string;
  completed_at?: string;
  current_step?: number;
  error_message?: string;
  steps?: Array<{ name?: string; type?: string }>;
  results?: Record<string, { job_id?: number | string; status?: string; published_layer?: string; layer_name?: string; bbox?: number[] | string }>;
  config?: Record<string, unknown>;
};

type LogEntry = {
  timestamp?: string;
  level?: string;
  module?: string;
  message?: string;
  exception?: string;
};

type ExecutionAuditTableProps = {
  pipelines: PipelineAuditRow[];
  pipelineLogs?: Record<string, LogEntry[] | string>;
  displayTimezone?: string;
  cancelingPipelineId?: number | string | null;
  onCancelPipeline?: (pipeline: PipelineAuditRow) => void;
  onFetchJobLogs?: (jobId: number | string) => void;
  onPreviewLayer?: (layerName: string, bbox?: string) => void;
  onRefresh?: () => void;
};

const statusBadgeClass = (status: string) => {
  const s = status.toLowerCase();
  if (s === 'completed' || s === 'published' || s === 'success') {
    return 'border-emerald-200 bg-emerald-50 text-emerald-700';
  }
  if (s === 'running' || s === 'pending') {
    return 'border-amber-200 bg-amber-50 text-amber-700 animate-pulse';
  }
  if (s === 'failed' || s === 'error' || s === 'cancelled' || s === 'canceled') {
    return 'border-rose-200 bg-rose-50 text-rose-700';
  }
  return 'border-slate-200 bg-slate-50 text-slate-600';
};

const displayStatus = (status: string) => {
  const s = status.toLowerCase();
  if (s === 'completed') return 'Published';
  if (s === 'running') return 'Running';
  if (s === 'failed') return 'Failed';
  return status || 'Pending';
};

const getPublishedLayer = (pipeline: PipelineAuditRow): string => {
  const results = pipeline.results || {};
  for (const value of Object.values(results)) {
    const layer = value?.published_layer || value?.layer_name;
    if (layer) return String(layer);
  }
  const cfg = pipeline.config || {};
  const fromConfig = cfg.geoserver_layer || cfg.layer_name || cfg.published_layer;
  if (fromConfig) return String(fromConfig);
  if (String(pipeline.status || '').toLowerCase() === 'running') return 'Processing raster...';
  return '—';
};

const getBbox = (pipeline: PipelineAuditRow): string => {
  const results = pipeline.results || {};
  for (const value of Object.values(results)) {
    if (value?.bbox) {
      return Array.isArray(value.bbox) ? `[${value.bbox.join(', ')}]` : String(value.bbox);
    }
  }
  const cfg = pipeline.config || {};
  const bounds = cfg.bounds || cfg.bbox || cfg.aoi_bbox;
  if (Array.isArray(bounds)) return `[${bounds.join(', ')}]`;
  if (typeof bounds === 'string' && bounds.trim()) return bounds;
  return '—';
};

const getStepLabel = (pipeline: PipelineAuditRow): string => {
  const steps = Array.isArray(pipeline.steps) ? pipeline.steps : [];
  if (!steps.length) return pipeline.pipeline_name || '—';
  const idx = typeof pipeline.current_step === 'number' ? pipeline.current_step : steps.length - 1;
  const step = steps[Math.min(Math.max(idx, 0), steps.length - 1)];
  const name = step?.name || 'step';
  if (String(pipeline.status || '').toLowerCase() === 'completed') {
    return name;
  }
  return `${idx + 1}/${steps.length} (${name})`;
};

function LogLevelBadge({ level }: { level?: string }) {
  const lv = String(level || 'INFO').toUpperCase();
  const cls =
    lv === 'ERROR' || lv === 'CRITICAL'
      ? 'bg-rose-600 text-white'
      : lv === 'WARN' || lv === 'WARNING'
        ? 'bg-amber-500 text-white'
        : 'bg-blue-600 text-white';
  return <span className={cn('rounded px-1 py-0.5 text-[9px] font-sans font-semibold', cls)}>{lv}</span>;
}

function ExpandedPipelineDetail({
  pipeline,
  pipelineLogs,
  displayTimezone,
  cancelingPipelineId,
  onCancelPipeline,
  onFetchJobLogs,
}: {
  pipeline: PipelineAuditRow;
  pipelineLogs?: Record<string, LogEntry[] | string>;
  displayTimezone?: string;
  cancelingPipelineId?: number | string | null;
  onCancelPipeline?: (pipeline: PipelineAuditRow) => void;
  onFetchJobLogs?: (jobId: number | string) => void;
}) {
  const status = String(pipeline.status || 'pending');
  const steps = Array.isArray(pipeline.steps) ? pipeline.steps : [];
  const results = pipeline.results || {};
  const currentIdx = typeof pipeline.current_step === 'number' ? pipeline.current_step : 0;
  const currentStep = steps[currentIdx];
  const currentResult = currentStep?.name ? results[currentStep.name] : undefined;
  const activeJobId = currentResult?.job_id;
  const createdAt = pipeline.created_at
    ? formatDateTimeWithTZ(pipeline.created_at, displayTimezone)
    : '—';

  const logs = activeJobId != null ? pipelineLogs?.[String(activeJobId)] : undefined;

  return (
    <div className="space-y-3 font-sans">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-3">
        <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600">
          <span className="flex items-center gap-1.5 font-bold text-slate-900">
            {pipeline.pipeline_name || 'master_pipeline'}
          </span>
          <span>
            ID: <strong className="text-slate-800">{pipeline.id}</strong>
          </span>
          <Badge className={cn('uppercase', statusBadgeClass(status))}>{status}</Badge>
          <span className="hidden md:inline">Created: {createdAt}</span>
          {steps.length > 0 ? (
            <span className="font-medium text-slate-800">
              Current step: {currentIdx + 1} / {steps.length}
              {currentStep?.name ? ` (${currentStep.name})` : ''}
            </span>
          ) : null}
        </div>
        <div className="flex items-center gap-2">
          {activeJobId != null && onFetchJobLogs ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-8 border-slate-200 text-xs"
              onClick={() => onFetchJobLogs(activeJobId)}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh Logs
            </Button>
          ) : null}
          {['running', 'pending'].includes(status.toLowerCase()) && onCancelPipeline ? (
            <Button
              type="button"
              size="sm"
              className="h-8 bg-rose-600 text-xs text-white hover:bg-rose-500"
              disabled={cancelingPipelineId === pipeline.id}
              onClick={() => onCancelPipeline(pipeline)}
            >
              <Ban className="h-3.5 w-3.5" />
              {cancelingPipelineId === pipeline.id ? 'Cancelling...' : 'Cancel Pipeline'}
            </Button>
          ) : null}
        </div>
      </div>

      {currentStep ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
          <div className="flex flex-wrap items-center gap-3">
            <span className="font-bold text-slate-800">
              {currentIdx + 1}. {currentStep.name}
            </span>
            {activeJobId != null ? (
              <Badge variant="subtle" className="font-mono">
                Job ID: {activeJobId}
              </Badge>
            ) : null}
            <Badge className={statusBadgeClass(String(currentResult?.status || status))}>
              {String(currentResult?.status || status).toLowerCase()}
            </Badge>
          </div>
        </div>
      ) : null}

      <div className="max-h-40 overflow-auto rounded-lg border border-slate-800 bg-slate-900 p-3 font-mono text-xs text-slate-100">
        <div className="mb-2 flex justify-between border-b border-slate-800 pb-1 text-[10px] text-slate-500">
          <span>{activeJobId != null ? `Logs for Job ${activeJobId}` : 'Terminal log stream'}</span>
          <span>
            {Array.isArray(logs) ? `${logs.length} entries` : logs ? '1 entry' : 'No logs loaded'}
          </span>
        </div>
        {Array.isArray(logs) && logs.length > 0 ? (
          logs.map((log, idx) => (
            <div key={idx} className="mb-1.5 flex flex-wrap items-start gap-2 text-slate-300">
              <span className="text-slate-500">{log.timestamp || ''}</span>
              <LogLevelBadge level={log.level} />
              {log.module ? <span className="text-blue-300">{log.module}</span> : null}
              <span>{log.message}</span>
              {log.exception ? <div className="w-full text-rose-300">{log.exception}</div> : null}
            </div>
          ))
        ) : typeof logs === 'string' ? (
          <pre className="whitespace-pre-wrap text-slate-300">{logs}</pre>
        ) : (
          <p className="text-slate-500">
            {activeJobId != null
              ? 'Click Refresh Logs to stream job output.'
              : 'Expand a running or completed step with a Job ID to inspect logs.'}
          </p>
        )}

        {steps.length > 0 ? (
          <div className="mt-3 space-y-2 border-t border-slate-800 pt-2">
            {steps.map((step, idx) => {
              const result = step.name ? results[step.name] : undefined;
              const jid = result?.job_id;
              const st = String(result?.status || (idx === currentIdx ? 'running' : 'pending'));
              return (
                <div key={`${pipeline.id}_${step.name}_${idx}`} className="flex flex-wrap items-center gap-2 text-[11px]">
                  <span className="text-slate-200">
                    {idx + 1}. {step.name}
                  </span>
                  <Badge className={cn('text-[10px]', statusBadgeClass(st))}>{st}</Badge>
                  {jid != null ? (
                    <>
                      <span className="text-slate-500">Job {jid}</span>
                      {onFetchJobLogs ? (
                        <button
                          type="button"
                          className="text-blue-300 underline-offset-2 hover:underline"
                          onClick={() => onFetchJobLogs(jid)}
                        >
                          Load logs
                        </button>
                      ) : null}
                    </>
                  ) : null}
                </div>
              );
            })}
          </div>
        ) : null}
      </div>

      {pipeline.error_message ? (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          <strong>Error:</strong> {pipeline.error_message}
        </div>
      ) : null}
    </div>
  );
}

export default function ExecutionAuditTable({
  pipelines,
  pipelineLogs = {},
  displayTimezone,
  cancelingPipelineId,
  onCancelPipeline,
  onFetchJobLogs,
  onPreviewLayer,
  onRefresh,
}: ExecutionAuditTableProps) {
  const [expanded, setExpanded] = useState<ExpandedState>({});
  const [pageSize, setPageSize] = useState(5);
  const [isFullscreen, setIsFullscreen] = useState(false);

  const data = useMemo(() => {
    const arr = Array.isArray(pipelines) ? [...pipelines] : [];
    arr.sort((a, b) => new Date(b?.created_at || 0).getTime() - new Date(a?.created_at || 0).getTime());
    return arr;
  }, [pipelines]);

  const counts = useMemo(() => {
    let running = 0;
    let completed = 0;
    let failed = 0;
    for (const p of data) {
      const s = String(p?.status || '').toLowerCase();
      if (s === 'running') running += 1;
      else if (s === 'completed') completed += 1;
      else if (s === 'failed') failed += 1;
    }
    return { running, completed, failed };
  }, [data]);

  const columns = useMemo<ColumnDef<PipelineAuditRow>[]>(
    () => [
      {
        id: 'runId',
        header: 'Run ID',
        cell: ({ row }) => (
          <span
            className={cn(
              'inline-flex items-center gap-2 font-bold',
              String(row.original.status || '').toLowerCase() === 'running'
                ? 'text-amber-600'
                : String(row.original.status || '').toLowerCase() === 'failed'
                  ? 'text-rose-600'
                  : 'text-blue-600',
            )}
          >
            {row.getIsExpanded() ? (
              <ChevronDown className="h-3 w-3 text-slate-400" />
            ) : (
              <ChevronRight className="h-3 w-3 text-slate-400" />
            )}
            #{row.original.id}
          </span>
        ),
      },
      {
        id: 'step',
        header: 'Step / Pipeline Name',
        cell: ({ row }) => <span className="text-slate-700">{getStepLabel(row.original)}</span>,
      },
      {
        id: 'layer',
        header: 'Published Layer Name',
        cell: ({ row }) => {
          const layer = getPublishedLayer(row.original);
          const processing = layer === 'Processing raster...';
          return (
            <span className={cn(processing ? 'italic text-slate-400' : 'text-slate-800')}>{layer}</span>
          );
        },
      },
      {
        id: 'bbox',
        header: 'Bounding Box (BBOX)',
        cell: ({ row }) => <span className="font-mono text-[11px] text-slate-500">{getBbox(row.original)}</span>,
      },
      {
        id: 'timestamp',
        header: 'Timestamp',
        cell: ({ row }) => (
          <span className="text-slate-500">
            {row.original.created_at
              ? formatDateTimeWithTZ(row.original.created_at, displayTimezone)
              : '—'}
          </span>
        ),
      },
      {
        id: 'status',
        header: 'Status',
        cell: ({ row }) => {
          const status = String(row.original.status || 'pending');
          return <Badge className={statusBadgeClass(status)}>{displayStatus(status)}</Badge>;
        },
      },
      {
        id: 'actions',
        header: () => <span className="block text-right">Actions</span>,
        cell: ({ row }) => {
          const status = String(row.original.status || '').toLowerCase();
          const layer = getPublishedLayer(row.original);
          const bbox = getBbox(row.original);
          const canPreview =
            Boolean(onPreviewLayer) &&
            layer &&
            layer !== '—' &&
            layer !== 'Processing raster...' &&
            (status === 'completed' || status === 'published');

          return (
            <div className="flex justify-end" onClick={(e) => e.stopPropagation()}>
              {canPreview ? (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="h-7 border-slate-200 text-[11px]"
                  onClick={() => onPreviewLayer?.(layer, bbox === '—' ? undefined : bbox)}
                >
                  <Eye className="h-3 w-3" />
                  Preview on Map
                </Button>
              ) : (
                <Button
                  type="button"
                  size="sm"
                  className="h-7 bg-amber-600 text-[11px] text-white hover:bg-amber-500"
                  onClick={() => row.toggleExpanded()}
                >
                  <Terminal className="h-3 w-3" />
                  Inspect Logs
                </Button>
              )}
            </div>
          );
        },
      },
    ],
    [displayTimezone, onPreviewLayer],
  );

  const table = useReactTable({
    data,
    columns,
    state: { expanded },
    onExpandedChange: setExpanded,
    getRowCanExpand: () => true,
    getCoreRowModel: getCoreRowModel(),
    getExpandedRowModel: getExpandedRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    initialState: {
      pagination: { pageSize: 5, pageIndex: 0 },
    },
  });

  React.useEffect(() => {
    table.setPageSize(pageSize);
  }, [pageSize, table]);

  const pageIndex = table.getState().pagination.pageIndex;
  const total = data.length;
  const from = total === 0 ? 0 : pageIndex * pageSize + 1;
  const to = Math.min(total, (pageIndex + 1) * pageSize);
  const pageCount = Math.max(1, table.getPageCount());

  const renderSubComponent = (row: Row<PipelineAuditRow>) => (
    <ExpandedPipelineDetail
      pipeline={row.original}
      pipelineLogs={pipelineLogs}
      displayTimezone={displayTimezone}
      cancelingPipelineId={cancelingPipelineId}
      onCancelPipeline={onCancelPipeline}
      onFetchJobLogs={onFetchJobLogs}
    />
  );

  return (
    <div
      className={cn(
        isFullscreen && 'fixed inset-0 z-[70] overflow-auto bg-slate-950/30 p-3 backdrop-blur-sm md:p-4',
      )}
    >
      <Card className={cn('border-slate-200 bg-white shadow-sm hover:shadow-sm', isFullscreen && 'min-h-full')}>
      <CardHeader className="flex flex-col gap-3 border-b border-slate-100 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <CardTitle className="flex items-center gap-2 text-sm font-bold text-slate-800">
            <Activity className="h-4 w-4 text-blue-600" />
            Execution Audit History
          </CardTitle>
          <CardDescription className="text-xs text-slate-500">
            Tap any row to view detailed step logs, pipeline status, or actions
          </CardDescription>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2 text-xs text-slate-500">
            <span>Rows per page:</span>
            <Select value={String(pageSize)} onValueChange={(v) => setPageSize(Number(v))}>
              <SelectTrigger className="h-8 w-[72px] border-slate-200 bg-white text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="5">5</SelectItem>
                <SelectItem value="10">10</SelectItem>
                <SelectItem value="20">20</SelectItem>
              </SelectContent>
            </Select>
          </div>
          {onRefresh ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-8 border-slate-200 text-xs"
              onClick={onRefresh}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </Button>
          ) : null}
          <Badge className="border-blue-200 bg-blue-50 text-blue-700">Live DB Sync</Badge>
          <Button
            type="button"
            variant="outline"
            size="icon"
            className="h-8 w-8 border-slate-200"
            onClick={() => setIsFullscreen((prev) => !prev)}
            title={isFullscreen ? 'Exit fullscreen' : 'Open fullscreen'}
          >
            {isFullscreen ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
          </Button>
        </div>
      </CardHeader>

      <CardContent className={cn('space-y-4 p-0', isFullscreen && 'flex min-h-[calc(100vh-8rem)] flex-col')}>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs text-slate-700">
            <thead className="border-b border-slate-200 bg-slate-50 font-mono text-[11px] uppercase text-slate-500">
              {table.getHeaderGroups().map((headerGroup) => (
                <tr key={headerGroup.id}>
                  {headerGroup.headers.map((header) => (
                    <th key={header.id} className="px-3 py-2.5 font-medium">
                      {header.isPlaceholder
                        ? null
                        : flexRender(header.column.columnDef.header, header.getContext())}
                    </th>
                  ))}
                </tr>
              ))}
            </thead>
            <tbody className="divide-y divide-slate-100 font-mono">
              {table.getRowModel().rows.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-3 py-8 text-center text-slate-500">
                    No pipelines found yet.
                  </td>
                </tr>
              ) : (
                table.getRowModel().rows.map((row) => (
                  <React.Fragment key={row.id}>
                    <tr
                      className={cn(
                        'cursor-pointer transition-colors hover:bg-slate-50',
                        row.getIsExpanded() && 'bg-blue-50/40',
                      )}
                      onClick={() => row.toggleExpanded()}
                    >
                      {row.getVisibleCells().map((cell) => (
                        <td key={cell.id} className="px-3 py-3 align-middle">
                          {flexRender(cell.column.columnDef.cell, cell.getContext())}
                        </td>
                      ))}
                    </tr>
                    {row.getIsExpanded() ? (
                      <tr key={`${row.id}-expanded`} className="border-y-2 border-blue-200 bg-slate-50">
                        <td colSpan={7} className="p-4">
                          {renderSubComponent(row)}
                        </td>
                      </tr>
                    ) : null}
                  </React.Fragment>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="flex flex-col gap-3 border-t border-slate-100 px-4 py-3 text-xs text-slate-500 sm:flex-row sm:items-center sm:justify-between">
          <div>
            Showing <strong className="text-slate-800">{from}</strong> to{' '}
            <strong className="text-slate-800">{to}</strong> of{' '}
            <strong className="text-slate-800">{total}</strong> entries · Running:{' '}
            {counts.running} · Completed: {counts.completed} · Failed: {counts.failed}
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-8 border-slate-200"
              onClick={() => table.previousPage()}
              disabled={!table.getCanPreviousPage()}
            >
              Previous
            </Button>
            <span className="font-mono text-slate-700">
              Page {pageIndex + 1} of {pageCount}
            </span>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-8 border-slate-200"
              onClick={() => table.nextPage()}
              disabled={!table.getCanNextPage()}
            >
              Next
            </Button>
          </div>
        </div>
      </CardContent>
      </Card>
    </div>
  );
}
