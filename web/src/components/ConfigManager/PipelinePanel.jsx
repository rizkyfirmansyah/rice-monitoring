import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Expand, Minimize, RefreshCw } from 'lucide-react';
import { Alert } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Dialog, DialogContent, DialogHeader, DialogFooter, DialogTitle } from '@/components/ui/dialog';
import { cn } from '@/lib/utils';

import { API_BASE_URL, monthOptions, monthsSelectOptions, allMonthsValue } from './utils';
import PipelineSequential from './PipelineSequential';
import PipelineModal, { ModalSection, ModalSubtext } from './PipelineModal';
import ExecutionAuditTable from '../ExecutionAuditTable';
import DeckGLMapViewer from '../DeckGLMapViewer';
import DeckGLGeoJsonMap from '../DeckGLGeoJsonMap';
import FileExplorer, { mapDataApiItem } from '../FileExplorer';
import AutomatedScheduleCard from '../AutomatedScheduleCard';
import PipelineActiveStepper from '../PipelineActiveStepper';
import Step1IngestConfirmModal from '../Step1IngestConfirmModal';
import Step3PhenologyConfirmModal from '../Step3PhenologyConfirmModal';
import Step4ClassificationConfirmModal from '../Step4ClassificationConfirmModal';
import Step5PublishConfirmModal from '../Step5PublishConfirmModal';
import PipelineJobIdSelect, { canConfirmWithJobId } from '../PipelineJobIdSelect';
import { useRole } from '@/context/RoleContext';

export default function PipelinePanel({
  getGroupId,
  pipelineId,
  pipeline,
  pipelineSummary,
  recentPipelines,
  step1Pipeline,
  step2Pipeline,
  step3Pipeline,
  step4Pipeline,
  inferenceOutputs,
  pipelineRequest,
  setPipelineRequest,
  selectedStep1JobId,
  pipelineLogs,
  fetchJobLogs,
  cancelingPipelineId,
  onCancelPipeline,
  pipelineLoading,
  step1Loading,
  step2Loading,
  step3Loading,
  step4Loading,
  geoserverPublishing,
  geoserverEnabled,
  hasPublishableInferenceTifs,
  hasPublishablePhenologyTifs,
  onRefreshOutputs,
  districts,
  districtsLoading,
  autoSaveConfigUpdates,
  slugifyAoiNames,
  scheduleTime,
  setScheduleTime,
  scheduleTimezone,
  scheduleTimezoneLabel,
  displayTimezone,
  scheduleNextRunTime,
  scheduleCheckpoint,
  scheduleNextWindow,
  scheduleLocked,
  setScheduleLocked,
  scheduleSaving,
  applyMasterSchedule,
  frequencyLocked,
  setFrequencyLocked,
  autoRunEnabled,
  setAutoRunEnabled,
  disableMasterSchedule,
  startMasterPipeline,
  runStep1,
  runStep2,
  runStep3,
  runStep4,
  publishToGeoServer,
  variables = {},
  availableStep1JobIds,
  availableStep2JobIds,
  availableStep3JobIds,
  setSelectedStep1JobId,
  selectedStep2JobId,
  setSelectedStep2JobId,
  selectedStep3JobId,
  setSelectedStep3JobId,
  step2Enabled,
  step3Enabled,
  step4Enabled,
  step4Completed,
  trainingSamplesMeta,
  trainingSamplesLoading,
  onRefreshTrainingSamplesMeta,
  onUploadTrainingSamplesZip,
  onSelectTrainingSamplesDataset,
  trainingSamplesUploading,
  trainingSamplesUploadFile,
  setTrainingSamplesUploadFile,
  viewMode = 'ops',
}) {
  const trainingSamplesFileInputRef = useRef(null);
  const [expandedOutputItems, setExpandedOutputItems] = useState(new Set());
  const [isOutputsExpanded, setIsOutputsExpanded] = useState(false);
  const [isImageriesExpanded, setisImageriesExpanded] = useState(false);
  const [showStep1Confirm, setShowStep1Confirm] = useState(false);
  const [showStep2Confirm, setShowStep2Confirm] = useState(false);
  const [showStep3Confirm, setShowStep3Confirm] = useState(false);
  const [showStep4Confirm, setShowStep4Confirm] = useState(false);
  const [showStep5Confirm, setShowStep5Confirm] = useState(false);
  const [showCleanupConfirm, setShowCleanupConfirm] = useState(false);
  const [cleanupToCancel, setCleanupToCancel] = useState(null);
  const [imageriesTree, setimageriesTree] = useState(() => new Map());
  const [sentinelExpandedItems, setSentinelExpandedItems] = useState(() => new Set());
  const [imageriesBaseDir, setimageriesBaseDir] = useState('');
  const [sentinelDeleteTarget, setSentinelDeleteTarget] = useState(null);
  const [sentinelDeleteBusy, setSentinelDeleteBusy] = useState(false);
  const [showCancelPipelineConfirm, setShowCancelPipelineConfirm] = useState(false);
  const [pipelineToCancel, setPipelineToCancel] = useState(null);
  const [showTrainingSamplesUploadModal, setShowTrainingSamplesUploadModal] = useState(false);
  const [trainingSamplesGeojson, setTrainingSamplesGeojson] = useState(null);
  const [trainingSamplesMapLoading, setTrainingSamplesMapLoading] = useState(false);
  const [trainingSamplesDatasets, setTrainingSamplesDatasets] = useState([]);
  const [trainingSamplesDatasetsLoading, setTrainingSamplesDatasetsLoading] = useState(false);
  const [selectingTrainingSamples, setSelectingTrainingSamples] = useState(false);
  const [selectedTrainingSamplesPath, setSelectedTrainingSamplesPath] = useState('');
  const [previewLayer, setPreviewLayer] = useState('');
  const [dataTreeNodes, setDataTreeNodes] = useState([]);
  const [dataTreeBaseDir, setDataTreeBaseDir] = useState('/app/data');
  const [dataTreeLoading, setDataTreeLoading] = useState(false);
  const [dataTreeError, setDataTreeError] = useState('');
  const [isPhenologyFullscreen, setIsPhenologyFullscreen] = useState(false);
  const { isAdmin } = useRole();

  const loadDataTreeRoot = async () => {
    try {
      setDataTreeLoading(true);
      setDataTreeError('');
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.get(`${apiUrl}/api/data`, { timeout: 60000, params: { path: '' } });
      const baseDir = resp?.data?.base_dir || '/app/data';
      const items = Array.isArray(resp?.data?.items) ? resp.data.items : [];
      setDataTreeBaseDir(baseDir);
      setDataTreeNodes(items.map(mapDataApiItem));
    } catch (e) {
      const errorMsg = e.response
        ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}`
        : e.message;
      setDataTreeError(errorMsg);
      setDataTreeNodes([]);
    } finally {
      setDataTreeLoading(false);
    }
  };

  const loadDataTreeChildren = async (relPath) => {
    const apiUrl = API_BASE_URL || '';
    const resp = await axios.get(`${apiUrl}/api/data`, {
      timeout: 60000,
      params: { path: relPath || '' },
    });
    if (resp?.data?.base_dir) setDataTreeBaseDir(resp.data.base_dir);
    const items = Array.isArray(resp?.data?.items) ? resp.data.items : [];
    return items.map(mapDataApiItem);
  };

  const filenameFromContentDisposition = (header, fallback) => {
    if (!header) return fallback;
    const match = /filename="?([^";]+)"?/i.exec(String(header));
    return match ? match[1] : fallback;
  };

  const saveBlobDownload = (blob, filename) => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  const downloadDataTreePaths = async (paths) => {
    const apiUrl = API_BASE_URL || '';
    const unique = [...new Set((paths || []).filter(Boolean))];
    if (!unique.length) return;

    if (unique.length === 1) {
      const resp = await axios.get(`${apiUrl}/api/data/download`, {
        params: { path: unique[0] },
        responseType: 'blob',
        timeout: 600000,
      });
      const name = filenameFromContentDisposition(
        resp.headers['content-disposition'],
        unique[0].split('/').pop() || 'download',
      );
      saveBlobDownload(resp.data, name);
      return;
    }

    const resp = await axios.post(
      `${apiUrl}/api/data/download`,
      { paths: unique },
      { responseType: 'blob', timeout: 600000 },
    );
    const name = filenameFromContentDisposition(resp.headers['content-disposition'], 'data_export.zip');
    saveBlobDownload(resp.data, name);
  };

  const deleteDataTreeBulk = async (nodes) => {
    const apiUrl = API_BASE_URL || '';
    const paths = (nodes || []).map((n) => n.path).filter(Boolean);
    await axios.post(`${apiUrl}/api/data/delete-bulk`, { paths }, { timeout: 600000 });
  };

  useEffect(() => {
    loadDataTreeRoot();
  }, []);

  useEffect(() => {
    if (viewMode !== 'models' && viewMode !== 'all') return;
    if (trainingSamplesMeta?.geojson || trainingSamplesGeojson) return;
    loadTrainingSamplesGeojson();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewMode, trainingSamplesMeta?.path]);

  const loadTrainingSamplesGeojson = async () => {
    try {
      setTrainingSamplesMapLoading(true);
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.get(`${apiUrl}/api/training-samples/geojson`, { timeout: 30000 });
      setTrainingSamplesGeojson(resp?.data?.geojson || null);
    } catch (e) {
      console.error('Failed to fetch training samples geojson:', e);
      setTrainingSamplesGeojson(null);
    } finally {
      setTrainingSamplesMapLoading(false);
    }
  };

  const handlePreviewLayer = (layerName) => {
    let qualified = String(layerName || '');
    if (qualified && !qualified.includes(':')) {
      qualified = `rice_monitoring:${qualified}`;
    }
    setPreviewLayer(qualified);
    const el = document.getElementById('mapPreviewCard');
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };

  const openTrainingSamplesChangeModal = () => {
    setShowTrainingSamplesUploadModal(true);
    loadTrainingSamplesDatasets();
  };

  const loadTrainingSamplesDatasets = async () => {
    try {
      setTrainingSamplesDatasetsLoading(true);
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.get(`${apiUrl}/api/training-samples/datasets`, { timeout: 15000 });
      const datasets = Array.isArray(resp?.data?.datasets) ? resp.data.datasets : [];
      setTrainingSamplesDatasets(datasets);
      const current = datasets.find((d) => d?.is_current)?.path || '';
      setSelectedTrainingSamplesPath((prev) => prev || current || '');
    } catch (e) {
      console.error('Failed to load training samples datasets:', e);
      setTrainingSamplesDatasets([]);
      setSelectedTrainingSamplesPath('');
    } finally {
      setTrainingSamplesDatasetsLoading(false);
    }
  };

  const handleUploadTrainingSamplesZip = async () => {
    const uploaded = await onUploadTrainingSamplesZip();
    if (!uploaded) return;

    setShowTrainingSamplesUploadModal(false);
    setTrainingSamplesUploadFile(null);
    setTrainingSamplesGeojson(null);
    await loadTrainingSamplesGeojson();
    await loadTrainingSamplesDatasets();
  };

  const handleSelectTrainingSamplesDataset = async () => {
    if (!selectedTrainingSamplesPath) return;
    try {
      setSelectingTrainingSamples(true);
      const ok = await onSelectTrainingSamplesDataset(selectedTrainingSamplesPath);
      if (!ok) return;
      setShowTrainingSamplesUploadModal(false);
      setTrainingSamplesGeojson(null);
      await Promise.all([
        loadTrainingSamplesGeojson(),
        loadTrainingSamplesDatasets(),
        onRefreshTrainingSamplesMeta?.(),
      ]);
    } finally {
      setSelectingTrainingSamples(false);
    }
  };

  const handleConfirmCancel = () => {
      if (!pipelineToCancel?.id) return;
      console.debug('Cancelling pipeline', pipelineToCancel.id);
      onCancelPipeline(pipelineToCancel.id);
      setShowCancelPipelineConfirm(false);
      setPipelineToCancel(null);
  };

  const step1Completed = step1Pipeline?.status === 'completed';
  const step2Completed = step2Pipeline?.status === 'completed';
  const step3Completed = step3Pipeline?.status === 'completed';

  const step2Selection = useMemo(() => {
    const raw = pipelineRequest?.collection;
    let items = [];
    if (Array.isArray(raw)) {
      items = raw;
    } else if (typeof raw === 'string') {
      items = raw.split(',').map((part) => part.trim()).filter(Boolean);
    } else if (raw != null) {
      items = [raw];
    }
    const normalized = items.map((item) => String(item).trim().toUpperCase()).filter(Boolean);
    if (normalized.length === 0) {
      normalized.push('S1');
    }

    const supported = new Set(['HLSS30', 'HLSL30', 'ECO_L2T_STARS', 'S1', 'S2']);
    const willProcess = normalized.filter((c) => supported.has(c));
    const willProcessToolkit = normalized.filter((c) => c === 'S2');
    const willProcessRsMapper = normalized.filter((c) => c !== 'S2' && supported.has(c));
    const willSkip = normalized.filter((c) => !supported.has(c));
    const hlsPrepEnabled = pipelineRequest?.hls_preprocessing_enabled !== false;
    const s2L2aNdvi = !!pipelineRequest?.s2_l2a_ndvi_enabled;
    const hlsCollectionIds = new Set(['HLSS30', 'HLSL30', 'ECO_L2T_STARS']);
    const hlsInCollection = normalized.filter((c) => hlsCollectionIds.has(c));
    const hasS1InCollection = normalized.includes('S1');
    const hasS2InCollection = normalized.includes('S2');
    return {
      normalized,
      willProcess,
      willProcessToolkit,
      willProcessRsMapper,
      willSkip,
      hlsPrepEnabled,
      s2L2aNdvi,
      hlsInCollection,
      hasS1InCollection,
      hasS2InCollection,
    };
  }, [pipelineRequest]);

  const wmsLayerOptions = useMemo(() => {
    const opts = [];
    const workspace = 'rice_monitoring';
    for (const p of Array.isArray(recentPipelines) ? recentPipelines : []) {
      const results = p?.results && typeof p.results === 'object' ? p.results : {};
      let layer = null;
      for (const value of Object.values(results)) {
        if (value?.published_layer || value?.layer_name) {
          layer = value.published_layer || value.layer_name;
          break;
        }
      }
      if (!layer) continue;
      let qualified = String(layer);
      if (!qualified.includes(':')) qualified = `${workspace}:${qualified}`;
      opts.push({
        value: qualified,
        label: `Run #${p.id}: ${p.pipeline_name || 'pipeline'} (${p.status || 'unknown'})`,
        bbox: p?.config?.bounds || p?.config?.bbox || undefined,
      });
    }
    return opts;
  }, [recentPipelines]);

  const fetchSentinelChildren = async (relPath = '') => {
    const key = relPath || '';

    setimageriesTree((prev) => {
      const next = new Map(prev);
      const current = next.get(key);
      next.set(key, { ...(current || {}), loading: true, error: '' });
      return next;
    });

    try {
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.get(`${apiUrl}/api/sentinel_downloads`, {
        timeout: 20000,
        params: { path: relPath || '' },
      });
      const baseDir = resp.data?.base_dir || '';
      const items = Array.isArray(resp.data?.items) ? resp.data.items : [];
      setimageriesBaseDir(baseDir);
      setimageriesTree((prev) => {
        const next = new Map(prev);
        next.set(key, { loading: false, error: '', items });
        return next;
      });
    } catch (e) {
      const errorMsg = e.response ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}` : e.message;
      setimageriesTree((prev) => {
        const next = new Map(prev);
        const current = next.get(key);
        next.set(key, { ...(current || {}), loading: false, error: errorMsg, items: (current && current.items) || [] });
        return next;
      });
    }
  };

  const clearSentinelCacheUnder = (prefixPath) => {
    const prefix = prefixPath ? `${prefixPath.replace(/\/$/, '')}/` : '';
    setimageriesTree((prev) => {
      const next = new Map();
      for (const [k, v] of prev.entries()) {
        if (k === prefixPath) continue;
        if (prefix && (k === prefixPath || k.startsWith(prefix))) continue;
        next.set(k, v);
      }
      return next;
    });
    setSentinelExpandedItems((prev) => {
      const next = new Set();
      for (const k of prev.values()) {
        if (k === prefixPath) continue;
        if (prefix && (k === prefixPath || k.startsWith(prefix))) continue;
        next.add(k);
      }
      return next;
    });
  };

  const refreshSentinelRoot = async () => {
    setimageriesTree(new Map());
    setSentinelExpandedItems(new Set());
    await fetchSentinelChildren('');
  };

  const toggleSentinelExpanded = async (relPath) => {
    const key = relPath || '';
    setSentinelExpandedItems((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
    const entry = imageriesTree.get(key);
    if (!entry || (!entry.loading && !Array.isArray(entry.items))) {
      await fetchSentinelChildren(key);
    }
  };

  const deleteSentinelItem = async (relPath) => {
    if (!relPath) return;
    try {
      setSentinelDeleteBusy(true);
      const apiUrl = API_BASE_URL || '';
      await axios.delete(`${apiUrl}/api/sentinel_downloads`, { timeout: 60000, params: { path: relPath } });

      const parent = relPath.includes('/') ? relPath.split('/').slice(0, -1).join('/') : '';
      clearSentinelCacheUnder(relPath);
      await fetchSentinelChildren(parent);
      setSentinelDeleteTarget(null);
    } catch (e) {
      const errorMsg = e.response ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}` : e.message;
      alert(`Failed to delete: ${errorMsg}`);
    } finally {
      setSentinelDeleteBusy(false);
    }
  };

  useEffect(() => {
    if (!isImageriesExpanded) return;
    if (!imageriesTree.has('')) {
      fetchSentinelChildren('');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isImageriesExpanded]);

  const imageriesStats = useMemo(() => {
    let files = 0;
    let bytes = 0;
    for (const entry of imageriesTree.values()) {
      const items = Array.isArray(entry?.items) ? entry.items : [];
      for (const it of items) {
        if (!it?.is_dir) {
          files += 1;
          bytes += Number(it?.size_bytes) || 0;
        }
      }
    }
    const gb = bytes / (1024 * 1024 * 1024);
    const mb = bytes / (1024 * 1024);
    const sizeStr = gb >= 1 ? `${gb.toFixed(1)}GB` : `${Math.round(mb)}MB`;
    return { files, bytes, sizeStr };
  }, [imageriesTree]);

  const step2CanConfirm = canConfirmWithJobId(availableStep1JobIds, selectedStep1JobId);

  const loadStep5DatasetCandidates = useCallback(async (datasetSource) => {
    const source = String(datasetSource || 'inference').toLowerCase() === 'phenology' ? 'phenology' : 'inference';
    const resp = await fetch(`${API_BASE_URL || ''}/api/results/${source}`);
    if (!resp.ok) {
      throw new Error(`Failed to load ${source} outputs (${resp.status})`);
    }
    const payload = await resp.json();
    const items = Array.isArray(payload?.items) ? payload.items : [];
    const parseTs = (value) => {
      const t = value ? Date.parse(String(value)) : NaN;
      return Number.isFinite(t) ? t : 0;
    };
    const candidates = items
      .filter((it) => !it?.is_dir && (
        source === 'phenology'
          ? /\.(tif|gpkg)$/i.test(String(it?.path || ''))
          : /_class_xgb\.tif$/i.test(String(it?.path || ''))
      ))
      .map((it) => ({
        relativePath: String(it.path || ''),
        name: String(it.path || '').split('/').pop(),
        createdAt: it?.created_at ? String(it.created_at) : '',
        modifiedAt: it?.modified_at ? String(it.modified_at) : '',
      }))
      .filter((it) => it.relativePath);
    candidates.sort((a, b) => {
      const bScore = parseTs(b.createdAt) || parseTs(b.modifiedAt);
      const aScore = parseTs(a.createdAt) || parseTs(a.modifiedAt);
      return bScore - aScore;
    });
    return candidates;
  }, []);

  return (
    <div id={getGroupId('Master Pipeline')} className="config-group pipeline-group">
      <Step1IngestConfirmModal
        open={showStep1Confirm}
        onOpenChange={setShowStep1Confirm}
        pipelineRequest={pipelineRequest || {}}
        setPipelineRequest={setPipelineRequest}
        variables={variables}
        apiBaseUrl={API_BASE_URL || ''}
        step1Loading={step1Loading}
        pipelineLoading={pipelineLoading}
        step1Status={step1Pipeline?.status || pipeline?.status || pipelineSummary?.status}
        onRunIndividually={runStep1}
        onRunPipeline={startMasterPipeline}
      />
      <Step3PhenologyConfirmModal
        open={showStep3Confirm}
        onOpenChange={setShowStep3Confirm}
        pipelineRequest={pipelineRequest || {}}
        availableStep2JobIds={availableStep2JobIds}
        selectedStep2JobId={selectedStep2JobId}
        setSelectedStep2JobId={setSelectedStep2JobId}
        step3Loading={step3Loading}
        step3Status={step3Pipeline?.status}
        step3Completed={step3Completed}
        onConfirmRun={runStep3}
      />
      <Step4ClassificationConfirmModal
        open={showStep4Confirm}
        onOpenChange={setShowStep4Confirm}
        pipelineRequest={pipelineRequest || {}}
        availableStep3JobIds={availableStep3JobIds}
        selectedStep3JobId={selectedStep3JobId}
        setSelectedStep3JobId={setSelectedStep3JobId}
        step4Loading={step4Loading}
        step4Status={step4Pipeline?.status}
        step4Completed={step4Completed}
        onConfirmRun={runStep4}
      />
      <Step5PublishConfirmModal
        open={showStep5Confirm}
        onOpenChange={setShowStep5Confirm}
        availableStep3JobIds={availableStep3JobIds}
        selectedStep3JobId={selectedStep3JobId}
        setSelectedStep3JobId={setSelectedStep3JobId}
        hasPublishableInferenceTifs={hasPublishableInferenceTifs}
        hasPublishablePhenologyTifs={hasPublishablePhenologyTifs}
        phenologyProcessingEnabled={!!pipelineRequest?.phenology_processing_enabled}
        publishing={geoserverPublishing}
        onConfirmPublish={publishToGeoServer}
        loadDatasetCandidates={loadStep5DatasetCandidates}
      />
      <Dialog open={showStep2Confirm} onOpenChange={(open) => !open && setShowStep2Confirm(false)}>
        <DialogContent className="max-w-4xl">
          <DialogHeader>
            <DialogTitle>Confirm Step 2: RS Preprocessing</DialogTitle>
          </DialogHeader>
          <div className="max-h-[70vh] overflow-y-auto pr-1">
            <div className="mb-3">
              <PipelineJobIdSelect
                label="Step 1 Job / Pipeline ID"
                options={availableStep1JobIds}
                value={selectedStep1JobId}
                onChange={(v) => setSelectedStep1JobId?.(v)}
                helperText="Required when prior Step 1 download runs exist."
              />
            </div>

            <div className="mb-3">
              <div className="mb-2 font-semibold">Selected collections</div>
              <div className="flex flex-wrap gap-2">
                {step2Selection.normalized.map((c) => (
                  <Badge key={c} variant="secondary">
                    {c}
                  </Badge>
                ))}
              </div>
            </div>

            <div className="mb-2 font-semibold">Step 2 execution plan</div>
            <div className="mb-3 text-sm text-slate-500">
              HLS / ECOSTRESS and Sentinel-2 L2A BOA NDVI run as two independent execution paths.
            </div>

            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <div
                className={cn(
                  'flex h-full flex-col rounded-lg border bg-white p-3',
                  step2Selection.hlsPrepEnabled ? 'border-emerald-300' : 'border-slate-200'
                )}
              >
                <div className="mb-2 flex items-center justify-between gap-2">
                  <span className="font-semibold">Execution A: HLS S30/L30/ECOSTRESS</span>
                  <Badge
                    variant="outline"
                    className={
                      step2Selection.hlsPrepEnabled
                        ? 'border-emerald-200 bg-emerald-100 text-emerald-800'
                        : 'border-slate-200 bg-slate-100 text-slate-600'
                    }
                  >
                    {step2Selection.hlsPrepEnabled ? 'Enabled' : 'Disabled'}
                  </Badge>
                </div>
                <div className="mb-2 text-sm text-slate-500">
                  RS-mapper path: mosaic → indices → merge → valid-values stack.
                </div>
                <div className="mb-2 flex flex-wrap gap-2">
                  {step2Selection.hlsInCollection.length > 0 ? (
                    step2Selection.hlsInCollection.map((c) => (
                      <Badge key={c} variant="outline" className="border-emerald-200 bg-emerald-50 text-emerald-700">
                        {c}
                      </Badge>
                    ))
                  ) : (
                    <Badge variant="outline" className="border-slate-200 bg-slate-50 text-slate-600">
                      None in Step 1 collection
                    </Badge>
                  )}
                </div>
                <div className="text-sm">
                  {step2Selection.hlsPrepEnabled ? (
                    <>
                      Preprocessing is <strong>on</strong>.
                      {step2Selection.hlsInCollection.length === 0
                        ? ' Add HLSS30, HLSL30, or ECOSTRESS to Collection and rerun Step 1 to feed this path.'
                        : ' Runs when Step 1 has delivered HLS tiles for the selected year.'}
                    </>
                  ) : (
                    <>
                      Preprocessing is <strong>off</strong> — mosaic / indices / merge for HLS will not run.
                    </>
                  )}
                </div>
              </div>

              <div
                className={cn(
                  'flex h-full flex-col rounded-lg border bg-white p-3',
                  step2Selection.s2L2aNdvi ? 'border-primary/60' : 'border-slate-200'
                )}
              >
                <div className="mb-2 flex items-center justify-between gap-2">
                  <span className="font-semibold">Execution B: Sentinel-2 L2A BOA NDVI</span>
                  <Badge
                    variant="outline"
                    className={
                      step2Selection.s2L2aNdvi
                        ? 'border-primary/30 bg-primary/10 text-primary'
                        : 'border-slate-200 bg-slate-100 text-slate-600'
                    }
                  >
                    {step2Selection.s2L2aNdvi ? 'Enabled' : 'Disabled'}
                  </Badge>
                </div>
                <div className="mb-2 text-sm text-slate-500">
                  Separate pipeline: cloud-masked BOA NDVI per scene + monthly min / median / max composites.
                </div>
                <div className="mb-2 flex flex-wrap gap-2">
                  {step2Selection.hasS2InCollection ? (
                    <Badge variant="outline" className="border-primary/30 bg-primary/10 text-primary">
                      S2 in Step 1 collection
                    </Badge>
                  ) : (
                    <Badge variant="outline" className="border-slate-200 bg-slate-50 text-slate-600">
                      S2 not in Step 1 collection
                    </Badge>
                  )}
                </div>
                <div className="text-sm">
                  {step2Selection.s2L2aNdvi ? (
                    <>
                      BOA NDVI path is <strong>on</strong>. Outputs go to <code>s2_l2a_ndvi/</code> and require
                      L2A granules under <code>s2/&lt;year&gt;/</code>.
                    </>
                  ) : (
                    <>
                      BOA NDVI path is <strong>off</strong>. Enable it in the sequential panel when you want
                      Sentinel-2 BOA temporal composites.
                    </>
                  )}
                </div>
                {!step2Selection.s2L2aNdvi && step2Selection.hasS2InCollection && (
                  <Alert variant="warning" className="mb-0 mt-3 py-2 text-sm">
                    S2 is selected, but BOA NDVI is off. Legacy Sentinel Toolkit COG parity may still run for S2.
                  </Alert>
                )}
              </div>
            </div>

            {step2Selection.hasS1InCollection && (
              <Alert variant="info" className="mb-2 mt-3 py-2">
                <strong>Sentinel-1 (Step 2):</strong> COG normalization and downstream S1 pixel / feature steps run
                independently of the two optical executions above.
              </Alert>
            )}

            <div className="mt-3">
              <div className="mb-2 font-semibold">Will skip (not yet supported)</div>
              <div className="flex flex-wrap gap-2">
                {step2Selection.willSkip.length > 0 ? (
                  step2Selection.willSkip.map((c) => (
                    <Badge key={c} variant="outline" className="border-rose-200 bg-rose-50 text-rose-700">
                      {c}
                    </Badge>
                  ))
                ) : (
                  <Badge variant="outline" className="border-slate-200 bg-slate-50 text-slate-600">
                    None
                  </Badge>
                )}
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="secondary" onClick={() => setShowStep2Confirm(false)}>
              Cancel
            </Button>
            <Button
              disabled={!step2CanConfirm || step2Loading}
              onClick={() => {
                setShowStep2Confirm(false);
                runStep2();
              }}
            >
              Confirm & Run Step 2
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Include all this modal here */}
      {showCleanupConfirm && cleanupToCancel && (
          <PipelineModal
            title="Confirm Sanity Cleanup"
            onClose={() => {
              setShowCleanupConfirm(false)
              setCleanupToCancel(null);
            }}
            closeOnBackdrop={true}
            actions={
              <>
                <button className="btn btn-secondary" 
                        onClick={() => {
                          setShowCleanupConfirm(false);
                          setCleanupToCancel(null);
                        }}>
                  Cancel
                </button>
                <button className="btn btn-primary"
                        onClick={() => {
                          setShowCleanupConfirm(false);
                          setCleanupToCancel(null);
                          setPipelineRequest((prev) => ({ ...prev, cleanup_raw: true }));
                          autoSaveConfigUpdates?.(
                            { AUTO_CLEANUP_INTERMEDIATE: 'true' },
                            'Auto-cleanup enabled — intermediates purge after publish',
                          );
                        }}>
                  Enable Cleanup
                </button>
              </>
            }
          >
            <ModalSection>
              This will delete Step 1–4 intermediates (downloads, mosaics, temporal stacks, shards, local results) after a successful publish. GeoServer WMS / PostGIS layers stay intact. This cannot be undone.
            </ModalSection>
          </PipelineModal>
      )}

      {showCancelPipelineConfirm && pipelineToCancel && (
        <Dialog
          open
          onOpenChange={(open) => {
            if (open) return;
            if (cancelingPipelineId !== null) return;
            setShowCancelPipelineConfirm(false);
            setPipelineToCancel(null);
          }}
        >
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{`Cancel pipeline ${pipelineToCancel.id}`}</DialogTitle>
            </DialogHeader>
            <div>
              <div>
                Are you sure you want to cancel pipeline{' '}
                <strong>{pipelineToCancel.pipeline_name || pipelineToCancel.id}</strong>?
              </div>
              <div className="mt-2 text-sm text-slate-500">Only pending/running executions can be cancelled.</div>
            </div>
            <DialogFooter>
              <Button
                variant="secondary"
                onClick={() => {
                  setShowCancelPipelineConfirm(false);
                  setPipelineToCancel(null);
                }}
                disabled={cancelingPipelineId !== null}
              >
                Close
              </Button>
              <Button onClick={handleConfirmCancel} disabled={cancelingPipelineId !== null}>
                {cancelingPipelineId ? 'Cancelling...' : 'Confirm cancel'}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}

      {showTrainingSamplesUploadModal && (
        <Dialog
          open
          onOpenChange={(open) => {
            if (open) return;
            if (trainingSamplesUploading || selectingTrainingSamples) return;
            setShowTrainingSamplesUploadModal(false);
          }}
        >
          <DialogContent className="max-w-2xl">
            <DialogHeader>
              <DialogTitle>Change Training Samples Shapefile</DialogTitle>
            </DialogHeader>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-12">
              <div className="rounded-lg border border-slate-200 bg-white p-3 md:col-span-7">
                <div className="mb-2 flex items-center justify-between gap-2">
                  <span className="font-semibold">Use Existing Dataset</span>
                  <Button
                    variant="outline"
                    size="icon"
                    className="h-8 w-8"
                    onClick={loadTrainingSamplesDatasets}
                    disabled={trainingSamplesDatasetsLoading || trainingSamplesUploading || selectingTrainingSamples}
                    title="Refresh"
                  >
                    <RefreshCw className={cn('h-3.5 w-3.5', trainingSamplesDatasetsLoading && 'animate-spin')} />
                  </Button>
                </div>
                {trainingSamplesDatasetsLoading ? (
                  <div className="text-sm text-slate-500">Loading available shapefiles...</div>
                ) : trainingSamplesDatasets.length === 0 ? (
                  <Alert variant="warning" className="mb-0 py-2">
                    No existing training sample shapefiles found.
                  </Alert>
                ) : (
                  <div style={{ maxHeight: 260, overflowY: 'auto' }}>
                    {trainingSamplesDatasets.map((ds) => (
                      <label
                        key={String(ds.path)}
                        className="mb-2 flex cursor-pointer items-start gap-2 text-sm text-slate-700"
                      >
                        <input
                          type="radio"
                          id={`training-samples-ds-${String(ds.path).replace(/[^a-zA-Z0-9_-]/g, '_')}`}
                          name="training-samples-dataset"
                          className="mt-0.5 h-4 w-4 shrink-0"
                          disabled={trainingSamplesUploading || selectingTrainingSamples}
                          checked={String(selectedTrainingSamplesPath) === String(ds.path)}
                          onChange={() => setSelectedTrainingSamplesPath(String(ds.path))}
                        />
                        <span>
                          <span className="font-semibold">{String(ds.name || ds.path)}</span>
                          {ds.is_current && (
                            <Badge variant="outline" className="ml-2 border-emerald-200 bg-emerald-100 text-emerald-800">
                              Current
                            </Badge>
                          )}
                          <div className="text-sm text-slate-500" style={{ wordBreak: 'break-all' }}>
                            {String(ds.path)}
                          </div>
                        </span>
                      </label>
                    ))}
                  </div>
                )}
              </div>
              <div
                role="button"
                tabIndex={0}
                className={cn(
                  'rounded-lg border border-slate-200 bg-white p-3 md:col-span-5',
                  !(trainingSamplesUploading || selectingTrainingSamples) &&
                    'cursor-pointer transition-colors hover:border-blue-300 hover:bg-slate-50',
                  (trainingSamplesUploading || selectingTrainingSamples) && 'cursor-not-allowed opacity-70',
                )}
                onClick={() => {
                  if (trainingSamplesUploading || selectingTrainingSamples) return;
                  trainingSamplesFileInputRef.current?.click();
                }}
                onKeyDown={(e) => {
                  if (e.key !== 'Enter' && e.key !== ' ') return;
                  e.preventDefault();
                  if (trainingSamplesUploading || selectingTrainingSamples) return;
                  trainingSamplesFileInputRef.current?.click();
                }}
              >
                <div className="mb-2 font-semibold">Upload New Dataset</div>
                <input
                  ref={trainingSamplesFileInputRef}
                  type="file"
                  accept=".zip,application/zip"
                  className="sr-only"
                  onChange={(e) => setTrainingSamplesUploadFile(e.target.files?.[0] || null)}
                  disabled={trainingSamplesUploading || selectingTrainingSamples}
                />
                {trainingSamplesUploadFile ? (
                  <p
                    className="break-all text-sm text-slate-500"
                    title={trainingSamplesUploadFile.name}
                  >
                    {trainingSamplesUploadFile.name}
                  </p>
                ) : (
                  <p className="text-sm text-slate-500">
                    Choose a zipped shapefile (.zip) containing at least <code>.shp</code>, <code>.shx</code>,{' '}
                    <code>.prj</code>, and <code>.dbf</code>.
                  </p>
                )}
              </div>
            </div>
            <div className="mt-3 text-sm text-slate-500">
              Tip: select an existing uploaded dataset first; upload only when none of the existing files are suitable.
            </div>
            <DialogFooter>
              <Button
                variant="secondary"
                onClick={() => {
                  setShowTrainingSamplesUploadModal(false);
                  setTrainingSamplesUploadFile(null);
                  setSelectedTrainingSamplesPath('');
                  if (trainingSamplesFileInputRef.current) {
                    trainingSamplesFileInputRef.current.value = '';
                  }
                }}
                disabled={trainingSamplesUploading || selectingTrainingSamples}
              >
                Cancel
              </Button>
              <Button
                variant="outline"
                onClick={handleSelectTrainingSamplesDataset}
                disabled={
                  trainingSamplesUploading ||
                  selectingTrainingSamples ||
                  trainingSamplesDatasetsLoading ||
                  !selectedTrainingSamplesPath
                }
              >
                {selectingTrainingSamples ? 'Applying...' : 'Use Selected Dataset'}
              </Button>
              <Button
                onClick={handleUploadTrainingSamplesZip}
                disabled={
                  trainingSamplesUploading ||
                  selectingTrainingSamples ||
                  !trainingSamplesUploadFile
                }
              >
                {trainingSamplesUploading ? 'Uploading...' : 'Upload & Use for Training'}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}

      {sentinelDeleteTarget && (
        <Dialog
          open
          onOpenChange={(open) => {
            if (open) return;
            if (sentinelDeleteBusy) return;
            setSentinelDeleteTarget(null);
          }}
        >
          <DialogContent>
            <DialogHeader>
              <DialogTitle>Confirm Delete (Imageries downloads)</DialogTitle>
            </DialogHeader>
            <div>
              <div>
                This will permanently delete{' '}
                <strong>{sentinelDeleteTarget?.is_dir ? 'the folder' : 'the file'}</strong>:
              </div>
              <div className="mt-1 text-sm text-slate-500">{sentinelDeleteTarget?.path}</div>
              <div className="mt-3">This action cannot be undone.</div>
            </div>
            <DialogFooter>
              <Button variant="secondary" onClick={() => setSentinelDeleteTarget(null)} disabled={sentinelDeleteBusy}>
                Cancel
              </Button>
              <Button
                variant="destructive"
                className="pipeline-output-delete-btn"
                onClick={() => deleteSentinelItem(sentinelDeleteTarget?.path)}
                disabled={sentinelDeleteBusy}
              >
                {sentinelDeleteBusy ? 'Deleting...' : 'Delete'}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}

      {(viewMode === 'ops' || viewMode === 'all') && (
        <>
          <div className="mb-4">
            <AutomatedScheduleCard
              districts={districts}
              districtsLoading={districtsLoading}
              pipelineRequest={pipelineRequest}
              setPipelineRequest={setPipelineRequest}
              scheduleTime={scheduleTime}
              scheduleTimezoneLabel={scheduleTimezoneLabel}
              scheduleLocked={scheduleLocked}
              setScheduleLocked={setScheduleLocked}
              scheduleSaving={scheduleSaving}
              applyMasterSchedule={applyMasterSchedule}
              autoRunEnabled={autoRunEnabled}
              setAutoRunEnabled={setAutoRunEnabled}
              disableMasterSchedule={disableMasterSchedule}
              startMasterPipeline={startMasterPipeline}
              pipelineLoading={pipelineLoading}
              autoSaveConfigUpdates={autoSaveConfigUpdates}
              slugifyAoiNames={slugifyAoiNames}
              scheduleNextRunTime={scheduleNextRunTime}
              scheduleCheckpoint={scheduleCheckpoint}
              scheduleNextWindow={scheduleNextWindow}
              displayTimezone={displayTimezone}
            />
          </div>

          <div className="mb-4">
            <PipelineActiveStepper
              pipeline={pipeline || pipelineSummary}
              recentPipelines={recentPipelines}
              targetLabel={
                Array.isArray(pipelineRequest?.aoi) && pipelineRequest.aoi.length
                  ? pipelineRequest.aoi.join(', ')
                  : undefined
              }
              canTriggerSteps={Boolean(
                Array.isArray(pipelineRequest?.aoi) &&
                  pipelineRequest.aoi.length > 0 &&
                  String(pipelineRequest?.years || '').trim() &&
                  Array.isArray(pipelineRequest?.months) &&
                  pipelineRequest.months.length > 0,
              )}
              phenologyOptionalEnabled={!!pipelineRequest?.phenology_processing_enabled}
              step1Enabled={!step1Loading}
              step2Enabled={step2Enabled && !step2Loading}
              step3Enabled={step3Enabled && !step3Loading}
              step4Enabled={
                !!pipelineRequest?.phenology_processing_enabled && step4Enabled && !step4Loading
              }
              step5Enabled={geoserverEnabled && !geoserverPublishing}
              step1Loading={step1Loading}
              step2Loading={step2Loading}
              step3Loading={step3Loading}
              step4Loading={step4Loading}
              step5Loading={geoserverPublishing}
              onRunStep1={() => setShowStep1Confirm(true)}
              onRunStep2={() => setShowStep2Confirm(true)}
              onRunStep3={() => setShowStep3Confirm(true)}
              onRunStep4={() => setShowStep4Confirm(true)}
              onRunStep5={() => setShowStep5Confirm(true)}
              onCancelPipeline={() => {
                const active =
                  pipeline ||
                  (Array.isArray(recentPipelines)
                    ? recentPipelines.find((p) =>
                        ['running', 'pending'].includes(String(p?.status || '').toLowerCase()),
                      )
                    : null);
                if (!active?.id) return;
                setPipelineToCancel(active);
                setShowCancelPipelineConfirm(true);
              }}
              onRefresh={onRefreshOutputs}
            />
          </div>

          <div className="mb-4">
            <DeckGLMapViewer
              layers={wmsLayerOptions}
              selectedLayer={previewLayer || undefined}
              onLayerChange={(layer) => setPreviewLayer(layer)}
              workspace="rice_monitoring"
              apiBaseUrl={API_BASE_URL || ''}
              syncFromGeoserver
            />
          </div>

          <div className="mb-4">
            <ExecutionAuditTable
              pipelines={recentPipelines || []}
              pipelineLogs={pipelineLogs}
              displayTimezone={displayTimezone}
              cancelingPipelineId={cancelingPipelineId}
              onCancelPipeline={(p) => {
                setPipelineToCancel(p);
                setShowCancelPipelineConfirm(true);
              }}
              onFetchJobLogs={fetchJobLogs}
              onPreviewLayer={handlePreviewLayer}
              onRefresh={onRefreshOutputs}
            />
          </div>
        </>
      )}

      {(viewMode === 'models' || viewMode === 'all') && (
        <>
          <div id={getGroupId('Training Samples')} className="config-group mb-4">
            {trainingSamplesLoading && !trainingSamplesMeta ? (
              <div className="pipeline-hint">Loading training samples metadata...</div>
            ) : (
              <DeckGLGeoJsonMap
                geojson={trainingSamplesMeta?.geojson || trainingSamplesGeojson}
                loading={trainingSamplesMapLoading}
                shapefilePath={trainingSamplesMeta?.path || null}
                sampleCount={trainingSamplesMeta?.count ?? null}
                labelCounts={trainingSamplesMeta?.label_counts || null}
                downloadUrl={`${API_BASE_URL || ''}/api/training-samples/download`}
                onChangeShapefile={openTrainingSamplesChangeModal}
                changeShapefileDisabled={trainingSamplesUploading || selectingTrainingSamples}
              />
            )}
          </div>

          <div className="mb-4">
            <div
              className={cn(
                isPhenologyFullscreen &&
                  'fixed inset-0 z-[70] overflow-auto bg-slate-950/30 p-3 backdrop-blur-sm md:p-4',
              )}
            >
              <Card className={cn('border-slate-200 bg-white shadow-sm hover:shadow-sm', isPhenologyFullscreen && 'min-h-full')}>
                <CardHeader className="flex flex-row items-start justify-between border-b border-slate-100 gap-3">
                  <div>
                    <CardTitle className="text-base text-slate-900">
                      Phenology Rule Calibration
                      <span className="ml-1.5 font-normal text-slate-400">(Phenology Threshold Defaults)</span>
                    </CardTitle>
                    <CardDescription className="text-xs text-slate-500">
                      Shared baseline rules applied during Step 4 (Phenology Classification).
                    </CardDescription>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="icon"
                    className="h-8 w-8 border-slate-200"
                    onClick={() => setIsPhenologyFullscreen((prev) => !prev)}
                    title={isPhenologyFullscreen ? 'Exit fullscreen' : 'Open fullscreen'}
                  >
                    {isPhenologyFullscreen ? <Minimize className="h-4 w-4" /> : <Expand className="h-4 w-4" />}
                  </Button>
                </CardHeader>
                <CardContent className={cn('pt-4', isPhenologyFullscreen && 'min-h-[calc(100vh-10rem)]')}>
                  <PipelineSequential
                    viewMode="models"
                    districtsLoading={districtsLoading}
                    districts={districts}
                    pipelineRequest={pipelineRequest}
                    setPipelineRequest={setPipelineRequest}
                    slugifyAoiNames={slugifyAoiNames}
                    autoSaveConfigUpdates={autoSaveConfigUpdates}
                    monthOptions={monthOptions}
                    monthsSelectOptions={monthsSelectOptions}
                    allMonthsValue={allMonthsValue}
                    frequencyLocked={frequencyLocked}
                    setFrequencyLocked={setFrequencyLocked}
                    scheduleSaving={scheduleSaving}
                    applyMasterSchedule={applyMasterSchedule}
                    scheduleTime={scheduleTime}
                    setScheduleTime={setScheduleTime}
                    scheduleLocked={scheduleLocked}
                    setScheduleLocked={setScheduleLocked}
                    scheduleTimezone={scheduleTimezone}
                    scheduleTimezoneLabel={scheduleTimezoneLabel}
                    displayTimezone={displayTimezone}
                    scheduleNextRunTime={scheduleNextRunTime}
                    scheduleCheckpoint={scheduleCheckpoint}
                    scheduleNextWindow={scheduleNextWindow}
                    autoRunEnabled={autoRunEnabled}
                    setAutoRunEnabled={setAutoRunEnabled}
                    disableMasterSchedule={disableMasterSchedule}
                    startMasterPipeline={startMasterPipeline}
                    pipelineLoading={pipelineLoading}
                    onRefreshOutputs={onRefreshOutputs}
                    pipeline={pipeline}
                    pipelineSummary={pipelineSummary}
                    pipelineLogs={pipelineLogs}
                    fetchJobLogs={fetchJobLogs}
                    step1Pipeline={step1Pipeline}
                    step1Loading={step1Loading}
                    step1Completed={step1Completed}
                    runStep1={runStep1}
                    step2Pipeline={step2Pipeline}
                    step2Loading={step2Loading}
                    step2Enabled={step2Enabled}
                    step2Completed={step2Completed}
                    setShowStep2Confirm={setShowStep2Confirm}
                    availableStep1JobIds={availableStep1JobIds}
                    selectedStep1JobId={selectedStep1JobId}
                    setSelectedStep1JobId={setSelectedStep1JobId}
                    step3Pipeline={step3Pipeline}
                    step3Loading={step3Loading}
                    step3Enabled={step3Enabled}
                    step3Completed={step3Completed}
                    runStep3={runStep3}
                    step4Pipeline={step4Pipeline}
                    step4Loading={step4Loading}
                    step4Enabled={step4Enabled}
                    step4Completed={step4Completed}
                    runStep4={runStep4}
                    availableStep2JobIds={availableStep2JobIds}
                    selectedStep2JobId={selectedStep2JobId}
                    setSelectedStep2JobId={setSelectedStep2JobId}
                    geoserverPublishing={geoserverPublishing}
                    geoserverEnabled={geoserverEnabled}
                    hasPublishableInferenceTifs={hasPublishableInferenceTifs}
                    hasPublishablePhenologyTifs={hasPublishablePhenologyTifs}
                    publishToGeoServer={publishToGeoServer}
                    availableStep3JobIds={availableStep3JobIds}
                    selectedStep3JobId={selectedStep3JobId}
                    setSelectedStep3JobId={setSelectedStep3JobId}
                    setShowCleanupConfirm={setShowCleanupConfirm}
                    setCleanupToCancel={setCleanupToCancel}
                  />
                </CardContent>
              </Card>
            </div>
          </div>

          <div className="mb-4">
            <FileExplorer
              rootLabel={`${dataTreeBaseDir.replace(/\/$/, '')}/`}
              rootPath={dataTreeBaseDir}
              nodes={dataTreeNodes}
              loading={dataTreeLoading}
              errorMessage={dataTreeError}
              emptyMessage="No folders found under the data volume yet."
              description="Live browse of the API data volume (Docker /app/data)"
              onLoadChildren={loadDataTreeChildren}
              onRefresh={loadDataTreeRoot}
              onDownload={downloadDataTreePaths}
              canDelete={isAdmin}
              onDeleteBulk={isAdmin ? deleteDataTreeBulk : undefined}
            />
          </div>
        </>
      )}
    </div>
  );
}

function formatSize(bytes) {
  const gb = bytes / (1024 * 1024 * 1024);
  const mb = bytes / (1024 * 1024);
  return gb >= 1 ? `${gb.toFixed(1)}GB` : `${Math.round(mb)}MB`;
}

function ImageriesTreeNode({ item, level, expandedItems, tree, onToggle, onDelete }) {
  const isDir = !!item?.is_dir;
  const relPath = item?.path || '';
  const isExpanded = isDir && expandedItems.has(relPath);
  const entry = tree.get(relPath);
  const children = entry?.items;
  const isLoading = !!entry?.loading;
  const error = entry?.error;

  const childStats = useMemo(() => {
    if (!Array.isArray(children) || children.length === 0) return null;
    let files = 0;
    let bytes = 0;
    for (const it of children) {
      if (!it?.is_dir) {
        files += 1;
        bytes += Number(it?.size_bytes) || 0;
      }
    }
    if (files === 0 && bytes === 0) return null;
    return { files, bytes };
  }, [children]);

  const indent = level * 16;

  return (
    <li className="pipeline-output-item" style={{ marginLeft: indent }}>
      <div
        className="pipeline-output-header"
        onClick={(e) => {
          e.stopPropagation();
          if (isDir) onToggle(relPath);
        }}
        style={{
          cursor: isDir ? 'pointer' : 'default',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          gap: '0.75rem',
        }}
        title={relPath}
      >
        <span className="pipeline-output-name">
          {isDir ? <span style={{ marginRight: '0.5rem', fontSize: '0.8rem' }}>{isExpanded ? '▼' : '▶'}</span> : <span style={{ marginRight: '1.15rem' }} />}
          {isDir ? 'DIR' : 'FILE'}: {item?.name || relPath}
        </span>

        <span style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
          {isDir && childStats && (
            <span style={{ fontSize: '0.85rem', color: '#666' }}>
              {childStats.files} files — {formatSize(childStats.bytes)}
            </span>
          )}
          {!isDir && <span className="pipeline-output-size">{formatSize(item?.size_bytes || 0)}</span>}
          <button
            className="btn btn-secondary btn-mini pipeline-tree-delete-btn"
            onClick={(e) => {
              e.stopPropagation();
              onDelete({ path: relPath, is_dir: isDir, name: item?.name });
            }}
            title={`Delete ${isDir ? 'folder' : 'file'}: ${relPath}`}
          >
            🗑️
          </button>
        </span>
      </div>

      {isDir && isExpanded && (
        <div className="pipeline-output-details" style={{ marginTop: '0.5rem' }}>
          {isLoading && <div className="pipeline-hint">Loading…</div>}
          {error && <div className="pipeline-hint">Error: {error}</div>}
          {Array.isArray(children) && children.length === 0 && <div className="pipeline-hint">Empty folder</div>}
          {Array.isArray(children) && children.length > 0 && (
            <ul className="pipeline-outputs-list" style={{ marginTop: '0.5rem' }}>
              {children.map((child) => (
                <ImageriesTreeNode
                  key={child.path}
                  item={child}
                  level={level + 1}
                  expandedItems={expandedItems}
                  tree={tree}
                  onToggle={onToggle}
                  onDelete={onDelete}
                />
              ))}
            </ul>
          )}
        </div>
      )}
    </li>
  );
}
