import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ChevronDown,
  ChevronRight,
  Download,
  FileText,
  Folder,
  FolderOpen,
  HardDrive,
  Loader2,
  RefreshCw,
  Trash2,
  X,
  Maximize2,
  Minimize2,
} from 'lucide-react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { cn } from '@/lib/utils';

export type FileExplorerNode = {
  name: string;
  path: string;
  is_dir?: boolean;
  description?: string;
  children?: FileExplorerNode[];
  /** When true, children were fetched from the API (may still be empty). */
  children_loaded?: boolean;
  size?: number | string;
};

type FileExplorerProps = {
  title?: string;
  description?: string;
  rootLabel?: string;
  rootPath?: string;
  nodes?: FileExplorerNode[];
  loading?: boolean;
  emptyMessage?: string;
  errorMessage?: string;
  /** Lazy-load directory children when a folder is expanded. */
  onLoadChildren?: (path: string) => Promise<FileExplorerNode[]>;
  onRefresh?: () => void;
  onSelect?: (node: FileExplorerNode) => void;
  /** Download one or more relative paths (single file or zip). */
  onDownload?: (paths: string[]) => Promise<void>;
  /** When true, show bulk delete (System Admin only). */
  canDelete?: boolean;
  /** Delete multiple files/folders by relative path. */
  onDeleteBulk?: (nodes: FileExplorerNode[]) => Promise<void>;
  className?: string;
};

export function formatBytes(bytes: number | string | undefined | null): string {
  const n = typeof bytes === 'string' ? Number(bytes) : Number(bytes);
  if (!Number.isFinite(n) || n < 0) return '—';
  if (n < 1024) return `${Math.round(n)} B`;
  const kb = n / 1024;
  if (kb < 1024) return `${kb < 10 ? kb.toFixed(1) : Math.round(kb)} KB`;
  const mb = kb / 1024;
  if (mb < 1024) return `${mb < 10 ? mb.toFixed(1) : Math.round(mb)} MB`;
  const gb = mb / 1024;
  return `${gb < 10 ? gb.toFixed(2) : gb.toFixed(1)} GB`;
}

function parseSize(size: number | string | undefined | null): number {
  const n = typeof size === 'string' ? Number(size) : Number(size);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

function upsertChildren(
  nodes: FileExplorerNode[],
  targetPath: string,
  children: FileExplorerNode[],
): FileExplorerNode[] {
  return nodes.map((node) => {
    if (node.path === targetPath) {
      return { ...node, children, children_loaded: true };
    }
    if (node.children?.length) {
      return { ...node, children: upsertChildren(node.children, targetPath, children) };
    }
    return node;
  });
}

function removeNodesFromTree(nodes: FileExplorerNode[], targetPaths: Set<string>): FileExplorerNode[] {
  const result: FileExplorerNode[] = [];
  for (const node of nodes) {
    if (targetPaths.has(node.path)) continue;
    if (node.children?.length) {
      const nextChildren = removeNodesFromTree(node.children, targetPaths);
      const changed =
        nextChildren.length !== node.children.length ||
        nextChildren.some((c, i) => c !== node.children![i]);
      if (changed) {
        const nextSize = nextChildren.reduce((sum, c) => sum + parseSize(c.size), 0);
        result.push({ ...node, children: nextChildren, size: nextSize });
        continue;
      }
    }
    result.push(node);
  }
  return result;
}

function collectNodesByPath(nodes: FileExplorerNode[], paths: Set<string>): FileExplorerNode[] {
  const found: FileExplorerNode[] = [];
  const walk = (list: FileExplorerNode[]) => {
    for (const node of list) {
      if (paths.has(node.path)) found.push(node);
      if (node.children?.length) walk(node.children);
    }
  };
  walk(nodes);
  return found;
}

function TreeNode({
  node,
  depth,
  expanded,
  loadingPaths,
  checkedPaths,
  onToggle,
  selectedPath,
  onSelect,
  onToggleCheck,
  onDownloadOne,
  downloadBusy,
}: {
  node: FileExplorerNode;
  depth: number;
  expanded: Set<string>;
  loadingPaths: Set<string>;
  checkedPaths: Set<string>;
  onToggle: (node: FileExplorerNode) => void;
  selectedPath?: string;
  onSelect?: (node: FileExplorerNode) => void;
  onToggleCheck: (node: FileExplorerNode, checked: boolean) => void;
  onDownloadOne?: (node: FileExplorerNode) => void;
  downloadBusy?: boolean;
}) {
  const isDir = Boolean(node.is_dir);
  const isOpen = expanded.has(node.path);
  const isSelected = selectedPath === node.path;
  const isChecked = checkedPaths.has(node.path);
  const isLoading = loadingPaths.has(node.path);
  const children = Array.isArray(node.children) ? node.children : [];
  const sizeLabel = formatBytes(node.size);

  return (
    <li>
      <div
        className={cn(
          'group flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-xs transition-colors',
          isSelected || isChecked ? 'bg-blue-50 text-blue-700' : 'text-slate-700 hover:bg-slate-50',
        )}
        style={{ paddingLeft: `${depth * 14 + 4}px` }}
      >
        <input
          type="checkbox"
          className="h-3.5 w-3.5 shrink-0 rounded border-slate-300 text-blue-600 accent-blue-600 focus:ring-blue-500"
          checked={isChecked}
          onChange={(e) => onToggleCheck(node, e.target.checked)}
          aria-label={`Select ${node.name}`}
        />

        <button
          type="button"
          className="flex min-w-0 flex-1 items-center gap-2 text-left"
          onClick={() => {
            if (isDir) onToggle(node);
            onSelect?.(node);
          }}
        >
          {isDir ? (
            isLoading ? (
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-slate-400" />
            ) : isOpen ? (
              <ChevronDown className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            )
          ) : (
            <span className="inline-block w-3.5 shrink-0" />
          )}
          {isDir ? (
            isOpen ? (
              <FolderOpen className="h-4 w-4 shrink-0 text-blue-600" />
            ) : (
              <Folder className="h-4 w-4 shrink-0 text-blue-500" />
            )
          ) : (
            <FileText className="h-4 w-4 shrink-0 text-slate-400" />
          )}
          <span className="truncate font-mono">{node.name}</span>
          {node.description ? (
            <span className="hidden truncate text-[11px] text-slate-400 sm:inline">
              ({node.description})
            </span>
          ) : null}
        </button>

        <span className="ml-auto flex shrink-0 items-center gap-1.5">
          <span
            className={cn(
              'min-w-[4.5rem] text-right font-mono text-[11px] tabular-nums',
              isDir ? 'text-slate-500' : 'text-slate-400',
            )}
            title={isDir ? 'Total size of all files in this folder' : undefined}
          >
            {sizeLabel}
          </span>
          {onDownloadOne ? (
            <button
              type="button"
              className={cn(
                'inline-flex h-6 w-6 items-center justify-center rounded-md text-slate-400 transition-colors',
                'hover:bg-blue-50 hover:text-blue-600',
                'opacity-70 group-hover:opacity-100 focus-visible:opacity-100',
              )}
              title={`Download ${isDir ? 'folder' : 'file'}: ${node.path}`}
              aria-label={`Download ${isDir ? 'folder' : 'file'} ${node.name}`}
              disabled={downloadBusy}
              onClick={(e) => {
                e.stopPropagation();
                onDownloadOne(node);
              }}
            >
              <Download className="h-3.5 w-3.5" />
            </button>
          ) : null}
        </span>
      </div>
      {isDir && isOpen && children.length > 0 ? (
        <ul className="space-y-0.5">
          {children.map((child) => (
            <TreeNode
              key={child.path}
              node={child}
              depth={depth + 1}
              expanded={expanded}
              loadingPaths={loadingPaths}
              checkedPaths={checkedPaths}
              onToggle={onToggle}
              selectedPath={selectedPath}
              onSelect={onSelect}
              onToggleCheck={onToggleCheck}
              onDownloadOne={onDownloadOne}
              downloadBusy={downloadBusy}
            />
          ))}
        </ul>
      ) : null}
      {isDir && isOpen && node.children_loaded && children.length === 0 && !isLoading ? (
        <p
          className="py-1 text-[11px] text-slate-400"
          style={{ paddingLeft: `${(depth + 1) * 14 + 22}px` }}
        >
          Empty folder
        </p>
      ) : null}
    </li>
  );
}

/** Normalize flat API items (path + is_dir) into a nested tree. */
export function buildTreeFromFlatItems(
  items: Array<{ path?: string; name?: string; is_dir?: boolean; size?: number | string; description?: string }>,
  baseDir = '',
): FileExplorerNode[] {
  const root: FileExplorerNode[] = [];
  const byPath = new Map<string, FileExplorerNode>();

  const ensureDir = (dirPath: string, name: string): FileExplorerNode => {
    const existing = byPath.get(dirPath);
    if (existing) return existing;
    const node: FileExplorerNode = { name, path: dirPath, is_dir: true, children: [] };
    byPath.set(dirPath, node);
    const parentSlash = dirPath.lastIndexOf('/');
    if (parentSlash === -1) {
      root.push(node);
    } else {
      const parentPath = dirPath.slice(0, parentSlash);
      const parentName = parentPath.split('/').pop() || parentPath;
      const parent = ensureDir(parentPath, parentName);
      parent.children = parent.children || [];
      parent.children.push(node);
    }
    return node;
  };

  for (const item of items || []) {
    const rel = String(item.path || item.name || '').replace(/^\.?\/+/, '');
    if (!rel) continue;
    const parts = rel.split('/').filter(Boolean);
    const name = parts[parts.length - 1];
    const isDir = Boolean(item.is_dir);

    if (parts.length > 1) {
      let acc = '';
      for (let i = 0; i < parts.length - 1; i += 1) {
        acc = acc ? `${acc}/${parts[i]}` : parts[i];
        ensureDir(acc, parts[i]);
      }
    }

    const node: FileExplorerNode = {
      name,
      path: rel,
      is_dir: isDir,
      size: item.size,
      description: item.description,
      children: isDir ? [] : undefined,
      children_loaded: false,
    };
    byPath.set(rel, node);

    if (parts.length === 1) {
      root.push(node);
    } else {
      const parentPath = parts.slice(0, -1).join('/');
      const parent = ensureDir(parentPath, parts[parts.length - 2]);
      parent.children = parent.children || [];
      if (!parent.children.some((c) => c.path === rel)) parent.children.push(node);
    }
  }

  void baseDir;
  return root;
}

/** Map a single `/api/data` item into a FileExplorer node. */
export function mapDataApiItem(item: {
  path?: string;
  name?: string;
  is_dir?: boolean;
  size_bytes?: number;
  description?: string;
}): FileExplorerNode {
  const path = String(item.path || item.name || '');
  const name = item.name || path.split('/').pop() || path;
  const isDir = Boolean(item.is_dir);
  return {
    name,
    path,
    is_dir: isDir,
    description: item.description,
    size: item.size_bytes,
    children: isDir ? [] : undefined,
    children_loaded: false,
  };
}

export default function FileExplorer({
  title = 'Datasets & Model Artifacts',
  description = 'Interactive browse of /app/data/ imagery, stacks, and inference outputs',
  rootLabel = '/app/data/',
  rootPath = '/app/data',
  nodes: nodesProp,
  loading = false,
  emptyMessage = 'No files available yet.',
  errorMessage,
  onLoadChildren,
  onRefresh,
  onSelect,
  onDownload,
  canDelete = false,
  onDeleteBulk,
  className,
}: FileExplorerProps) {
  const [tree, setTree] = useState<FileExplorerNode[]>(() => nodesProp || []);
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const [selectedPath, setSelectedPath] = useState<string | undefined>();
  const [checkedPaths, setCheckedPaths] = useState<Set<string>>(() => new Set());
  const [loadingPaths, setLoadingPaths] = useState<Set<string>>(() => new Set());
  const [downloadBusy, setDownloadBusy] = useState(false);
  const [bulkDeleteOpen, setBulkDeleteOpen] = useState(false);
  const [bulkDeleteBusy, setBulkDeleteBusy] = useState(false);
  const [bulkDeleteError, setBulkDeleteError] = useState('');
  const [actionError, setActionError] = useState('');
  const [isFullscreen, setIsFullscreen] = useState(false);

  useEffect(() => {
    setTree(nodesProp || []);
    if (nodesProp && nodesProp.length > 0) {
      setExpanded((prev) => (prev.size > 0 ? prev : new Set(nodesProp.slice(0, 3).map((n) => n.path))));
    }
  }, [nodesProp]);

  const selectedNodes = useMemo(
    () => collectNodesByPath(tree, checkedPaths),
    [tree, checkedPaths],
  );

  const onToggle = useCallback(
    async (node: FileExplorerNode) => {
      const path = node.path;
      const willOpen = !expanded.has(path);

      setExpanded((prev) => {
        const next = new Set(prev);
        if (next.has(path)) next.delete(path);
        else next.add(path);
        return next;
      });

      if (!willOpen || !node.is_dir || !onLoadChildren) return;
      if (node.children_loaded) return;

      setLoadingPaths((prev) => new Set(prev).add(path));
      try {
        const children = await onLoadChildren(path);
        setTree((prev) => upsertChildren(prev, path, children));
      } catch {
        // Parent handles surfacing errors; keep folder expandable for retry.
      } finally {
        setLoadingPaths((prev) => {
          const next = new Set(prev);
          next.delete(path);
          return next;
        });
      }
    },
    [expanded, onLoadChildren],
  );

  const handleSelect = useCallback(
    (node: FileExplorerNode) => {
      setSelectedPath(node.path);
      onSelect?.(node);
    },
    [onSelect],
  );

  const handleToggleCheck = useCallback((node: FileExplorerNode, checked: boolean) => {
    setCheckedPaths((prev) => {
      const next = new Set(prev);
      if (checked) next.add(node.path);
      else next.delete(node.path);
      return next;
    });
    setActionError('');
  }, []);

  const clearSelection = useCallback(() => {
    setCheckedPaths(new Set());
    setActionError('');
  }, []);

  const runDownload = useCallback(
    async (paths: string[]) => {
      if (!onDownload || paths.length === 0) return;
      setDownloadBusy(true);
      setActionError('');
      try {
        await onDownload(paths);
      } catch (e: unknown) {
        const msg =
          e && typeof e === 'object' && 'response' in e
            ? String(
                (e as { response?: { data?: { detail?: string } }; message?: string }).response?.data?.detail
                  || (e as { message?: string }).message
                  || 'Download failed',
              )
            : e instanceof Error
              ? e.message
              : 'Download failed';
        setActionError(msg);
      } finally {
        setDownloadBusy(false);
      }
    },
    [onDownload],
  );

  const handleDownloadOne = useCallback(
    (node: FileExplorerNode) => {
      runDownload([node.path]);
    },
    [runDownload],
  );

  const handleDownloadSelected = useCallback(() => {
    runDownload(Array.from(checkedPaths));
  }, [checkedPaths, runDownload]);

  const handleConfirmBulkDelete = useCallback(async () => {
    if (!onDeleteBulk || selectedNodes.length === 0) return;
    setBulkDeleteBusy(true);
    setBulkDeleteError('');
    try {
      await onDeleteBulk(selectedNodes);
      const pathsToRemove = new Set(selectedNodes.map((n) => n.path));
      setTree((prev) => removeNodesFromTree(prev, pathsToRemove));
      setExpanded((prev) => {
        const next = new Set(prev);
        pathsToRemove.forEach((p) => next.delete(p));
        return next;
      });
      if (selectedPath && pathsToRemove.has(selectedPath)) setSelectedPath(undefined);
      setCheckedPaths(new Set());
      setBulkDeleteOpen(false);
    } catch (e: unknown) {
      const msg =
        e && typeof e === 'object' && 'response' in e
          ? String(
              (e as { response?: { data?: { detail?: string } }; message?: string }).response?.data?.detail
                || (e as { message?: string }).message
                || 'Delete failed',
            )
          : e instanceof Error
            ? e.message
            : 'Delete failed';
      setBulkDeleteError(msg);
    } finally {
      setBulkDeleteBusy(false);
    }
  }, [onDeleteBulk, selectedNodes, selectedPath]);

  const showBulkDelete = Boolean(canDelete && onDeleteBulk);
  const selectionCount = checkedPaths.size;

  return (
    <div
      className={cn(
        isFullscreen && 'fixed inset-0 z-[70] overflow-auto bg-slate-950/30 p-3 backdrop-blur-sm md:p-4',
      )}
    >
      <Card
        className={cn(
          'border-slate-200 bg-white shadow-sm hover:shadow-sm',
          isFullscreen && 'mx-auto min-h-full w-full max-w-none',
          className,
        )}
      >
      <CardHeader className="border-b border-slate-100 pb-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <CardTitle className="flex items-center gap-2 text-base text-slate-900">
              <HardDrive className="h-4 w-4 text-blue-600" />
              {title}
            </CardTitle>
            <CardDescription className="text-xs text-slate-500">{description}</CardDescription>
          </div>
          <div className="flex items-center gap-2">
            {onRefresh ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 gap-1 px-2 text-[11px]"
                onClick={onRefresh}
                disabled={loading}
              >
                <RefreshCw className={cn('h-3 w-3', loading && 'animate-spin')} />
                Refresh
              </Button>
            ) : null}
            <Badge variant="subtle" className="font-mono text-[11px]">
              {rootLabel}
            </Badge>
            <Button
              type="button"
              variant="outline"
              size="icon"
              className="h-7 w-7"
              onClick={() => setIsFullscreen((prev) => !prev)}
              title={isFullscreen ? 'Exit fullscreen' : 'Open fullscreen'}
            >
              {isFullscreen ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
            </Button>
          </div>
        </div>
      </CardHeader>
      <CardContent className="p-4">
        <div className="mb-2 flex items-center gap-2 text-xs font-semibold text-slate-700">
          <FolderOpen className="h-4 w-4 text-blue-600" />
          <span className="font-mono">{rootPath || rootLabel}</span>
        </div>

        {selectionCount > 0 ? (
          <div className="mb-2 flex flex-wrap items-center gap-2 rounded-lg border border-blue-100 bg-blue-50/60 px-3 py-2">
            <span className="text-xs font-medium text-blue-800">
              {selectionCount} selected
            </span>
            <div className="flex flex-wrap items-center gap-1.5">
              {onDownload ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1 px-2 text-[11px] border-blue-200 bg-white"
                  onClick={handleDownloadSelected}
                  disabled={downloadBusy}
                >
                  {downloadBusy ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Download className="h-3 w-3" />
                  )}
                  Download
                </Button>
              ) : null}
              {showBulkDelete ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1 px-2 text-[11px] border-red-200 bg-white text-red-700 hover:bg-red-50 hover:text-red-800"
                  onClick={() => {
                    setBulkDeleteError('');
                    setBulkDeleteOpen(true);
                  }}
                  disabled={bulkDeleteBusy}
                >
                  <Trash2 className="h-3 w-3" />
                  Delete
                </Button>
              ) : null}
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 gap-1 px-2 text-[11px] text-slate-600"
                onClick={clearSelection}
              >
                <X className="h-3 w-3" />
                Clear
              </Button>
            </div>
          </div>
        ) : null}

        {actionError ? (
          <p className="mb-2 px-2 text-xs text-red-600">{actionError}</p>
        ) : null}
        {errorMessage ? (
          <p className="px-2 py-3 text-center text-xs text-red-600">{errorMessage}</p>
        ) : null}
        {loading ? (
          <p className="px-2 py-6 text-center text-xs text-slate-500">Loading file tree…</p>
        ) : tree.length === 0 ? (
          <p className="px-2 py-6 text-center text-xs text-slate-500">{emptyMessage}</p>
        ) : (
          <ul
            className={cn(
              'space-y-0.5 overflow-auto rounded-lg border border-slate-100 bg-slate-50/50 p-2',
              isFullscreen ? 'max-h-[72vh]' : 'max-h-80',
            )}
          >
            {tree.map((node) => (
              <TreeNode
                key={node.path}
                node={node}
                depth={0}
                expanded={expanded}
                loadingPaths={loadingPaths}
                checkedPaths={checkedPaths}
                onToggle={onToggle}
                selectedPath={selectedPath}
                onSelect={handleSelect}
                onToggleCheck={handleToggleCheck}
                onDownloadOne={onDownload ? handleDownloadOne : undefined}
                downloadBusy={downloadBusy}
              />
            ))}
          </ul>
        )}
      </CardContent>

      <Dialog
        open={bulkDeleteOpen}
        onOpenChange={(open) => {
          if (open) return;
          if (bulkDeleteBusy) return;
          setBulkDeleteOpen(false);
          setBulkDeleteError('');
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Delete {selectionCount} item(s)?</DialogTitle>
            <DialogDescription>
              This will permanently delete the selected files and folders. This action cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <ul className="max-h-40 space-y-1 overflow-auto rounded-md border border-slate-100 bg-slate-50 px-3 py-2 text-xs font-mono text-slate-700">
            {selectedNodes.map((node) => (
              <li key={node.path} className="break-all">
                {node.is_dir ? '[dir] ' : '[file] '}
                {node.path}
              </li>
            ))}
          </ul>
          {bulkDeleteError ? (
            <p className="text-xs text-red-600">{bulkDeleteError}</p>
          ) : null}
          <DialogFooter className="gap-2 sm:gap-0">
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setBulkDeleteOpen(false);
                setBulkDeleteError('');
              }}
              disabled={bulkDeleteBusy}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="destructive"
              onClick={handleConfirmBulkDelete}
              disabled={bulkDeleteBusy}
            >
              {bulkDeleteBusy ? 'Deleting…' : 'Delete selected'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      </Card>
    </div>
  );
}
