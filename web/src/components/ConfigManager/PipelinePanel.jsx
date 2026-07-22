import React, { useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import { Alert, Badge, Button, Card, Col, Form, Modal, Row } from 'react-bootstrap';

import { API_BASE_URL, monthOptions, monthsSelectOptions, allMonthsValue, formatDateTimeWithTZ } from './utils';
import PipelineSequential from './PipelineSequential';
import PipelineModal, { ModalSection, ModalSubtext } from './PipelineModal';

export default function PipelinePanel({
  getGroupId,
  pipelineId,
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
  setTrainingSamplesUploadFile,
}) {
  const [expandedOutputItems, setExpandedOutputItems] = useState(new Set());
  const [isOutputsExpanded, setIsOutputsExpanded] = useState(false);
  const [isImageriesExpanded, setisImageriesExpanded] = useState(false);
  const [isPipelinesExpanded, setIsPipelinesExpanded] = useState(false);
  const [expandedPipelineItems, setExpandedPipelineItems] = useState(new Set());
  const [showStep2Confirm, setShowStep2Confirm] = useState(false);
  const [showCleanupConfirm, setShowCleanupConfirm] = useState(false);
  const [cleanupToCancel, setCleanupToCancel] = useState(null);
  const [imageriesTree, setimageriesTree] = useState(() => new Map());
  const [sentinelExpandedItems, setSentinelExpandedItems] = useState(() => new Set());
  const [imageriesBaseDir, setimageriesBaseDir] = useState('');
  const [sentinelDeleteTarget, setSentinelDeleteTarget] = useState(null);
  const [sentinelDeleteBusy, setSentinelDeleteBusy] = useState(false);
  const [showCancelPipelineConfirm, setShowCancelPipelineConfirm] = useState(false);
  const [pipelineToCancel, setPipelineToCancel] = useState(null);
  const [showTrainingSamplesMap, setShowTrainingSamplesMap] = useState(false);
  const [showTrainingSamplesUploadModal, setShowTrainingSamplesUploadModal] = useState(false);
  const [trainingSamplesGeojson, setTrainingSamplesGeojson] = useState(null);
  const [trainingSamplesMapLoading, setTrainingSamplesMapLoading] = useState(false);
  const [trainingSamplesDatasets, setTrainingSamplesDatasets] = useState([]);
  const [trainingSamplesDatasetsLoading, setTrainingSamplesDatasetsLoading] = useState(false);
  const [selectingTrainingSamples, setSelectingTrainingSamples] = useState(false);
  const [selectedTrainingSamplesPath, setSelectedTrainingSamplesPath] = useState('');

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

  const buildTrainingSamplesMapSrcDoc = (geojson) => {
    const payload = JSON.stringify(geojson || { type: 'FeatureCollection', features: [] }).replace(/<\/script>/gi, '<\\/script>');
    return `<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
  <style>
    html, body, #map { height: 100%; margin: 0; }
    .legend { background: white; padding: 6px 8px; border-radius: 4px; box-shadow: 0 1px 4px rgba(0,0,0,0.25); font: 12px/1.3 sans-serif; }
    .dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; margin-right: 6px; }
    .feature-popup { font: 12px/1.4 sans-serif; min-width: 220px; }
    .feature-popup-title { font-weight: 700; margin-bottom: 6px; }
    .feature-popup-table { width: 100%; border-collapse: collapse; }
    .feature-popup-table th, .feature-popup-table td { border-bottom: 1px solid #e5e7eb; padding: 4px 6px; text-align: left; vertical-align: top; }
    .feature-popup-table th { color: #334155; width: 42%; font-weight: 600; background: #f8fafc; }
    .feature-popup-table td { color: #0f172a; word-break: break-word; }
  </style>
</head>
<body>
  <div id="map"></div>
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <script>
    const data = ${payload};
    const map = L.map('map');
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; OpenStreetMap contributors'
    }).addTo(map);
    function labelVal(props) {
      if (!props) return null;
      const v = props.value;
      if (v === 0 || v === 1) return v;
      const cls = String(props.class || '').toLowerCase().replace(/\\s|-/g, '');
      if (cls === 'rice' || cls === 'ricearea') return 1;
      if (cls === 'nonrice') return 0;
      return null;
    }
    function styleFn(feature) {
      const lv = labelVal(feature.properties);
      const color = lv === 1 ? '#16a34a' : lv === 0 ? '#dc2626' : '#2563eb';
      return { color, weight: 1.2, fillColor: color, fillOpacity: 0.28 };
    }
    function esc(v) {
      return String(v)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    }
    function niceLabel(key) {
      const custom = {
        GRID_ID: 'Grid ID',
        area_ha: 'Area (ha)',
        class: 'Class',
        value: 'Label',
      };
      if (custom[key]) return custom[key];
      return key.replace(/_/g, ' ').replace(/\b\w/g, (m) => m.toUpperCase());
    }
    function displayVal(key, rawVal) {
      if (rawVal === null || rawVal === undefined || rawVal === '') return '-';
      if (key === 'value') {
        const num = Number(rawVal);
        if (num === 1) return 'Rice (1)';
        if (num === 0) return 'Non-rice (0)';
      }
      if (typeof rawVal === 'number') {
        return Number.isInteger(rawVal) ? String(rawVal) : rawVal.toFixed(4).replace(/0+$/, '').replace(/\.$/, '');
      }
      return String(rawVal);
    }
    function popupHtml(feature) {
      const props = feature && feature.properties ? feature.properties : {};
      const hidden = new Set(['Shape_Leng', 'Shape_Area']);
      const preferred = ['GRID_ID', 'class', 'value', 'area_ha'];
      const ordered = [];
      for (const k of preferred) {
        if (Object.prototype.hasOwnProperty.call(props, k) && !hidden.has(k)) ordered.push(k);
      }
      for (const k of Object.keys(props)) {
        if (!ordered.includes(k) && !hidden.has(k)) ordered.push(k);
      }
      if (ordered.length === 0) {
        return '<div class="feature-popup"><div class="feature-popup-title">Sample details</div><div>No properties available.</div></div>';
      }
      const rows = ordered
        .map((k) => '<tr><th>' + esc(niceLabel(k)) + '</th><td>' + esc(displayVal(k, props[k])) + '</td></tr>')
        .join('');
      return '<div class="feature-popup"><div class="feature-popup-title">Sample details</div><table class="feature-popup-table"><tbody>' + rows + '</tbody></table></div>';
    }
    const layer = L.geoJSON(data, {
      style: styleFn,
      onEachFeature: (f, l) => l.bindPopup(popupHtml(f), { maxWidth: 360 })
    }).addTo(map);
    if (layer.getBounds && layer.getBounds().isValid()) map.fitBounds(layer.getBounds(), { padding: [12, 12] });
    else map.setView([-8.4, 115.1], 9);
    const legend = L.control({ position: 'bottomright' });
    legend.onAdd = function() {
      const div = L.DomUtil.create('div', 'legend');
      div.innerHTML =
        '<div><span class="dot" style="background:#16a34a"></span>Rice (1)</div>' +
        '<div><span class="dot" style="background:#dc2626"></span>Non-rice (0)</div>';
      return div;
    };
    legend.addTo(map);
  </script>
</body>
</html>`;
  };

  const toggleTrainingSamplesMap = async () => {
    const opening = !showTrainingSamplesMap;
    setShowTrainingSamplesMap(opening);
    if (!opening) return;
    if (trainingSamplesMeta?.geojson || trainingSamplesGeojson) return;
    await loadTrainingSamplesGeojson();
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
    setShowTrainingSamplesMap(true);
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
      setShowTrainingSamplesMap(true);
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

  const sortedRecentPipelines = useMemo(() => {
    const arr = Array.isArray(recentPipelines) ? recentPipelines.slice() : [];
    arr.sort((a, b) => new Date(b?.created_at || 0) - new Date(a?.created_at || 0));
    return arr;
  }, [recentPipelines]);

  const runningPipelines = useMemo(
    () => sortedRecentPipelines.filter((p) => String(p?.status || '').toLowerCase() === 'running'),
    [sortedRecentPipelines]
  );
  const completedPipelines = useMemo(
    () => sortedRecentPipelines.filter((p) => String(p?.status || '').toLowerCase() === 'completed'),
    [sortedRecentPipelines]
  );
  const failedPipelines = useMemo(
    () => sortedRecentPipelines.filter((p) => String(p?.status || '').toLowerCase() === 'failed'),
    [sortedRecentPipelines]
  );
  const otherPipelines = useMemo(
    () => sortedRecentPipelines.filter((p) => !['running', 'completed', 'failed'].includes(String(p?.status || '').toLowerCase())),
    [sortedRecentPipelines]
  );

  const togglePipelineExpanded = (pipelineKey) => {
    setExpandedPipelineItems((prev) => {
      const next = new Set(prev);
      if (next.has(pipelineKey)) next.delete(pipelineKey);
      else next.add(pipelineKey);
      return next;
    });
  };

  const renderPipelineRow = (p) => {
    const pid = p?.id;
    const key = `pipeline_${pid}`;
    const isExpanded = expandedPipelineItems.has(key);
    const statusLower = String(p?.status || 'pending').toLowerCase();
    const createdAt = p?.created_at ? formatDateTimeWithTZ(p.created_at, displayTimezone) : '-';
    const completedAt = p?.completed_at ? formatDateTimeWithTZ(p.completed_at, displayTimezone) : null;
    const steps = Array.isArray(p?.steps) ? p.steps : [];
    const results = p?.results && typeof p.results === 'object' ? p.results : {};

    return (
      <div key={key} className="pipeline-status-item pipeline-status-collapsible">
        <div className="pipeline-status-collapsible-header"
            onClick={() => togglePipelineExpanded(key)}
            role="button"
            aria-label="Toggle pipeline details"
            style={{ cursor: 'pointer' }}
        >
          <div className="pipeline-header-left">
            <span style={{ marginRight: '0.5rem', fontSize: '0.9rem' }}>{isExpanded ? '▼' : '▶'}</span>
            <strong>{p?.pipeline_name || 'pipeline'}</strong>
            <span style={{ color: '#666' }}>ID {pid}</span>
            <span className={`status-badge status-${statusLower}`}>{p?.status || 'pending'}</span>
          </div>
          {['running', 'pending'].includes(statusLower) && (
            <button
              onClick={(e) => {
                e.stopPropagation();
                setPipelineToCancel(p);
                setShowCancelPipelineConfirm(true);
              }}
              className="btn btn-warning pipeline-output-cancel-btn"
              disabled={cancelingPipelineId === pid}
              title="Cancel this pipeline execution"
            >
              {cancelingPipelineId === pid ? 'Cancelling...' : 'Cancel'}
            </button>
          )}
        </div>

        {isExpanded && (
          <div className="pipeline-status-collapsible-body">
            <div className="pipeline-status-meta">
              <div>
                <strong>Created:</strong> {createdAt}
              </div>
              {completedAt && (
                <div>
                  <strong>Completed:</strong> {completedAt}
                </div>
              )}
              {typeof p?.current_step === 'number' && steps.length > 0 && (
                <div>
                  <strong>Current step:</strong> {p.current_step + 1} / {steps.length}{' '}
                  {steps[p.current_step]?.name ? `(${steps[p.current_step].name})` : ''}
                </div>
              )}
              {p?.error_message && (
                <div className="pipeline-error" style={{ marginTop: '0.5rem' }}>
                  <strong>Error:</strong> {p.error_message}
                </div>
              )}
            </div>

            {steps.length > 0 && (
              <div style={{ marginTop: '0.5rem' }}>
                <div className="pipeline-hint" style={{ margin: 0 }}>
                  <strong>Steps & Jobs</strong>
                </div>
                <ul className="pipeline-steps-list" style={{ marginTop: '0.5rem' }}>
                  {steps.map((s, idx) => {
                    const r = results?.[s.name] || {};
                    const jid = r?.job_id;
                    const st = r?.status || (idx === p?.current_step ? 'running' : 'pending');
                    return (
                      <li key={`${key}_${s.name}`} className="pipeline-step">
                        <div className="pipeline-step-main">
                          <span className="pipeline-step-name">
                            {idx + 1}. {s.name}
                          </span>
                          <span className={`pipeline-step-status status-${String(st).toLowerCase()}`}>{st}</span>
                        </div>
                        {jid && (
                          <div className="pipeline-step-meta">
                            Job ID: {jid}{' '}
                            <button className="btn btn-secondary btn-mini" onClick={() => fetchJobLogs(jid)}>
                              Load logs
                            </button>
                          </div>
                        )}
                        {jid && pipelineLogs[jid] && (
                          <div className="pipeline-logs-container">
                            <div className="pipeline-logs-header">
                              <span>Logs for Job {jid}</span>
                              <span className="pipeline-logs-count">
                                {Array.isArray(pipelineLogs[jid]) ? pipelineLogs[jid].length : 0} entries
                              </span>
                            </div>
                            <div className="pipeline-logs-content">
                              {Array.isArray(pipelineLogs[jid]) ? (
                                pipelineLogs[jid].map((log, logIdx) => {
                                  const levelLower = String(log?.level || 'INFO').toLowerCase();
                                  return (
                                    <div key={logIdx} className={`pipeline-log-entry log-level-${levelLower}`}>
                                      <span className="log-timestamp">{log.timestamp}</span>
                                      <span className={`log-level-badge log-level-${levelLower}`}>{log.level || 'INFO'}</span>
                                      {log.module && <span className="log-module">{log.module}</span>}
                                      <span className="log-message">{log.message}</span>
                                      {log.exception && <div className="log-exception">{log.exception}</div>}
                                    </div>
                                  );
                                })
                              ) : (
                                <pre className="pipeline-logs">{String(pipelineLogs[jid])}</pre>
                              )}
                            </div>
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
          </div>
        )}
      </div>
    );
  };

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

  return (
    <div id={getGroupId('Master Pipeline')} className="config-group pipeline-group">
      <Modal show={showStep2Confirm} onHide={() => setShowStep2Confirm(false)} centered size="xl">
        <Modal.Header closeButton>
          <Modal.Title>Confirm Step 2: RS Preprocessing</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <div className="mb-3">
            <div className="fw-semibold mb-2">Selected collections</div>
            <div className="d-flex flex-wrap gap-2">
              {step2Selection.normalized.map((c) => (
                <Badge key={c} bg="secondary" pill>
                  {c}
                </Badge>
              ))}
            </div>
          </div>

          <div className="mb-2 fw-semibold">Step 2 execution plan</div>
          <div className="text-muted small mb-3">
            HLS / ECOSTRESS and Sentinel-2 L2A BOA NDVI run as two independent execution paths.
          </div>

          <Row className="g-3">
            <Col md={6}>
              <Card border={step2Selection.hlsPrepEnabled ? 'success' : 'secondary'} className="h-100">
                <Card.Header className="d-flex justify-content-between align-items-center">
                  <span className="fw-semibold">Execution A: HLS S30/L30/ECOSTRESS</span>
                  <Badge bg={step2Selection.hlsPrepEnabled ? 'success' : 'secondary'}>
                    {step2Selection.hlsPrepEnabled ? 'Enabled' : 'Disabled'}
                  </Badge>
                </Card.Header>
                <Card.Body>
                  <div className="small text-muted mb-2">
                    RS-mapper path: mosaic → indices → merge → valid-values stack.
                  </div>
                  <div className="d-flex flex-wrap gap-2 mb-2">
                    {step2Selection.hlsInCollection.length > 0 ? (
                      step2Selection.hlsInCollection.map((c) => (
                        <Badge key={c} bg="success-subtle" text="success" pill>
                          {c}
                        </Badge>
                      ))
                    ) : (
                      <Badge bg="light" text="dark" pill>
                        None in Step 1 collection
                      </Badge>
                    )}
                  </div>
                  <div className="small">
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
                </Card.Body>
              </Card>
            </Col>

            <Col md={6}>
              <Card border={step2Selection.s2L2aNdvi ? 'primary' : 'secondary'} className="h-100">
                <Card.Header className="d-flex justify-content-between align-items-center">
                  <span className="fw-semibold">Execution B: Sentinel-2 L2A BOA NDVI</span>
                  <Badge bg={step2Selection.s2L2aNdvi ? 'primary' : 'secondary'}>
                    {step2Selection.s2L2aNdvi ? 'Enabled' : 'Disabled'}
                  </Badge>
                </Card.Header>
                <Card.Body>
                  <div className="small text-muted mb-2">
                    Separate pipeline: cloud-masked BOA NDVI per scene + monthly min / median / max composites.
                  </div>
                  <div className="d-flex flex-wrap gap-2 mb-2">
                    {step2Selection.hasS2InCollection ? (
                      <Badge bg="primary-subtle" text="primary" pill>
                        S2 in Step 1 collection
                      </Badge>
                    ) : (
                      <Badge bg="light" text="dark" pill>
                        S2 not in Step 1 collection
                      </Badge>
                    )}
                  </div>
                  <div className="small">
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
                    <Alert variant="warning" className="mt-3 mb-0 py-2 small">
                      S2 is selected, but BOA NDVI is off. Legacy Sentinel Toolkit COG parity may still run for S2.
                    </Alert>
                  )}
                </Card.Body>
              </Card>
            </Col>
          </Row>

          {step2Selection.hasS1InCollection && (
            <Alert variant="info" className="mt-3 mb-2 py-2">
              <strong>Sentinel-1 (Step 2):</strong> COG normalization and downstream S1 pixel / feature steps run
              independently of the two optical executions above.
            </Alert>
          )}

          <div className="mt-3">
            <div className="fw-semibold mb-2">Will skip (not yet supported)</div>
            <div className="d-flex flex-wrap gap-2">
              {step2Selection.willSkip.length > 0 ? (
                step2Selection.willSkip.map((c) => (
                  <Badge key={c} bg="danger" pill>
                    {c}
                  </Badge>
                ))
              ) : (
                <Badge bg="light" text="dark" pill>
                  None
                </Badge>
              )}
            </div>
          </div>

          {selectedStep1JobId && (
            <div className="mt-3">
              <div className="fw-semibold mb-1">Step 1 job</div>
              <code>{selectedStep1JobId}</code>
            </div>
          )}
        </Modal.Body>
        <Modal.Footer>
          <Button variant="secondary" onClick={() => setShowStep2Confirm(false)}>
            Cancel
          </Button>
          <Button
            variant="primary"
            onClick={() => {
              setShowStep2Confirm(false);
              runStep2();
            }}
          >
            Confirm & Run Step 2
          </Button>
        </Modal.Footer>
      </Modal>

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
                        }}>
                  Enable Cleanup
                </button>
              </>
            }
          >
            <ModalSection>
              This will delete downloaded imagery and intermediate data after a successful publish. This cannot be undone.
            </ModalSection>
          </PipelineModal>
      )}

      {showCancelPipelineConfirm && pipelineToCancel && (
        <Modal
          show
          centered
          backdrop={cancelingPipelineId !== null ? 'static' : true}
          keyboard={cancelingPipelineId === null}
          onHide={() => {
            if (cancelingPipelineId !== null) return;
            setShowCancelPipelineConfirm(false);
            setPipelineToCancel(null);
          }}
        >
          <Modal.Header closeButton={cancelingPipelineId === null}>
            <Modal.Title>{`Cancel pipeline ${pipelineToCancel.id}`}</Modal.Title>
          </Modal.Header>
          <Modal.Body>
            <div>
              Are you sure you want to cancel pipeline{' '}
              <strong>{pipelineToCancel.pipeline_name || pipelineToCancel.id}</strong>?
            </div>
            <div className="text-muted small mt-2">Only pending/running executions can be cancelled.</div>
          </Modal.Body>
          <Modal.Footer>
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
            <Button variant="primary" onClick={handleConfirmCancel} disabled={cancelingPipelineId !== null}>
              {cancelingPipelineId ? 'Cancelling...' : 'Confirm cancel'}
            </Button>
          </Modal.Footer>
        </Modal>
      )}

      {showTrainingSamplesUploadModal && (
        <Modal
          show
          centered
          size="lg"
          backdrop={trainingSamplesUploading || selectingTrainingSamples ? 'static' : true}
          keyboard={!(trainingSamplesUploading || selectingTrainingSamples)}
          onHide={() => {
            if (trainingSamplesUploading || selectingTrainingSamples) return;
            setShowTrainingSamplesUploadModal(false);
          }}
          onShow={loadTrainingSamplesDatasets}
        >
          <Modal.Header closeButton={!(trainingSamplesUploading || selectingTrainingSamples)}>
            <Modal.Title>Change Training Samples Shapefile</Modal.Title>
          </Modal.Header>
          <Modal.Body>
            <Row className="g-3">
              <Col md={7}>
                <Card>
                  <Card.Header className="d-flex justify-content-between align-items-center">
                    <span className="fw-semibold">Use Existing Dataset</span>
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      onClick={loadTrainingSamplesDatasets}
                      disabled={trainingSamplesDatasetsLoading || trainingSamplesUploading || selectingTrainingSamples}
                    >
                      Refresh
                    </Button>
                  </Card.Header>
                  <Card.Body>
                    {trainingSamplesDatasetsLoading ? (
                      <div className="text-muted small">Loading available shapefiles...</div>
                    ) : trainingSamplesDatasets.length === 0 ? (
                      <Alert variant="warning" className="mb-0 py-2">
                        No existing training sample shapefiles found.
                      </Alert>
                    ) : (
                      <div style={{ maxHeight: 260, overflowY: 'auto' }}>
                        {trainingSamplesDatasets.map((ds) => (
                          <Form.Check
                            key={String(ds.path)}
                            type="radio"
                            id={`training-samples-ds-${String(ds.path).replace(/[^a-zA-Z0-9_-]/g, '_')}`}
                            name="training-samples-dataset"
                            className="mb-2"
                            disabled={trainingSamplesUploading || selectingTrainingSamples}
                            checked={String(selectedTrainingSamplesPath) === String(ds.path)}
                            onChange={() => setSelectedTrainingSamplesPath(String(ds.path))}
                            label={
                              <span>
                                <span className="fw-semibold">{String(ds.name || ds.path)}</span>
                                {ds.is_current && (
                                  <Badge bg="success" className="ms-2">
                                    Current
                                  </Badge>
                                )}
                                <div className="text-muted small" style={{ wordBreak: 'break-all' }}>
                                  {String(ds.path)}
                                </div>
                              </span>
                            }
                          />
                        ))}
                      </div>
                    )}
                  </Card.Body>
                </Card>
              </Col>
              <Col md={5}>
                <Card>
                  <Card.Header className="fw-semibold">Upload New Dataset</Card.Header>
                  <Card.Body>
                    <div className="small text-muted">
                      Choose a zipped shapefile (.zip) containing at least <code>.shp</code>, <code>.shx</code>,{' '}
                      <code>.prj</code>, and <code>.dbf</code>.
                    </div>
                    <div className="mt-2">
                      <input
                        type="file"
                        accept=".zip,application/zip"
                        onChange={(e) => setTrainingSamplesUploadFile(e.target.files?.[0] || null)}
                        disabled={trainingSamplesUploading || selectingTrainingSamples}
                      />
                    </div>
                  </Card.Body>
                </Card>
              </Col>
            </Row>
            <div className="text-muted small mt-3">
              Tip: select an existing uploaded dataset first; upload only when none of the existing files are suitable.
            </div>
          </Modal.Body>
          <Modal.Footer>
            <Button
              variant="secondary"
              onClick={() => {
                setShowTrainingSamplesUploadModal(false);
                setTrainingSamplesUploadFile(null);
                setSelectedTrainingSamplesPath('');
              }}
              disabled={trainingSamplesUploading || selectingTrainingSamples}
            >
              Cancel
            </Button>
            <Button
              variant="outline-primary"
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
              variant="primary"
              onClick={handleUploadTrainingSamplesZip}
              disabled={trainingSamplesUploading || selectingTrainingSamples}
            >
              {trainingSamplesUploading ? 'Uploading...' : 'Upload & Use for Training'}
            </Button>
          </Modal.Footer>
        </Modal>
      )}

      {sentinelDeleteTarget && (
        <Modal
          show
          centered
          backdrop={sentinelDeleteBusy ? 'static' : true}
          keyboard={!sentinelDeleteBusy}
          onHide={() => {
            if (sentinelDeleteBusy) return;
            setSentinelDeleteTarget(null);
          }}
        >
          <Modal.Header closeButton={!sentinelDeleteBusy}>
            <Modal.Title>Confirm Delete (Imageries downloads)</Modal.Title>
          </Modal.Header>
          <Modal.Body>
            <div>
              This will permanently delete{' '}
              <strong>{sentinelDeleteTarget?.is_dir ? 'the folder' : 'the file'}</strong>:
            </div>
            <div className="text-muted small mt-1">{sentinelDeleteTarget?.path}</div>
            <div className="mt-3">This action cannot be undone.</div>
          </Modal.Body>
          <Modal.Footer>
            <Button variant="secondary" onClick={() => setSentinelDeleteTarget(null)} disabled={sentinelDeleteBusy}>
              Cancel
            </Button>
            <Button
              variant="danger"
              className="pipeline-output-delete-btn"
              onClick={() => deleteSentinelItem(sentinelDeleteTarget?.path)}
              disabled={sentinelDeleteBusy}
            >
              {sentinelDeleteBusy ? 'Deleting...' : 'Delete'}
            </Button>
          </Modal.Footer>
        </Modal>
      )}
      <div className="d-flex align-items-center justify-content-between gap-2 flex-wrap">
        <h3 className="group-title mb-0">Configuration Manager</h3>
        <Button
          variant="outline-secondary"
          size="sm"
          onClick={onRefreshOutputs}
          title="Refresh inference outputs, pipeline statuses, and available Step 1/2 job IDs"
        >
          Refresh Outputs & Status
        </Button>
      </div>

      <div className="pipeline-status">
        <div className="pipeline-status-row">
          <div className="pipeline-status-section">
            <div className="pipeline-status-title">Pipelines</div>

            {pipelineId && (
              <div className="pipeline-status-item">
                <strong>Selected master pipeline</strong>: ID {pipelineId} -{' '}
                <span className={`status-badge status-${(pipelineSummary?.status || 'pending').toLowerCase()}`}>
                  {pipelineSummary?.status || 'pending'}
                </span>
              </div>
            )}

            <div
              className="pipeline-output-path"
              onClick={() => setIsPipelinesExpanded(!isPipelinesExpanded)}
              style={{ cursor: 'pointer', userSelect: 'none', marginTop: '0.5rem' }}
            >
              <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem', flex: 1 }}>
                <span style={{ fontSize: '0.9rem' }}>{isPipelinesExpanded ? '▼' : '▶'}</span>
                <strong>Recent pipelines</strong>
                <span style={{ fontSize: '0.85rem', color: '#666' }}>({sortedRecentPipelines.length})</span>
                <span style={{ fontSize: '0.85rem', color: '#666', marginLeft: '0.25rem' }}>
                  Running: {runningPipelines.length} • Completed: {completedPipelines.length} • Failed: {failedPipelines.length} • Other: {otherPipelines.length}
                </span>
              </div>
            </div>

            {isPipelinesExpanded && (
              <div style={{ maxHeight: 360, overflow: 'auto', marginTop: '0.75rem' }}>
                {sortedRecentPipelines.length === 0 ? (
                  <div className="pipeline-status-item pipeline-hint">No pipelines found yet.</div>
                ) : (
                  <>
                    {runningPipelines.length > 0 && (
                      <div className="pipeline-hint" style={{ margin: '0.25rem 0 0.5rem 0' }}>
                        <strong>Running</strong> ({runningPipelines.length})
                      </div>
                    )}
                    {runningPipelines.map(renderPipelineRow)}

                    {completedPipelines.length > 0 && (
                      <div className="pipeline-hint" style={{ margin: '0.75rem 0 0.5rem 0' }}>
                        <strong>Completed</strong> ({completedPipelines.length})
                      </div>
                    )}
                    {completedPipelines.map(renderPipelineRow)}

                    {failedPipelines.length > 0 && (
                      <div className="pipeline-hint" style={{ margin: '0.75rem 0 0.5rem 0' }}>
                        <strong>Failed</strong> ({failedPipelines.length})
                      </div>
                    )}
                    {failedPipelines.map(renderPipelineRow)}

                    {otherPipelines.length > 0 && (
                      <div className="pipeline-hint" style={{ margin: '0.75rem 0 0.5rem 0' }}>
                        <strong>Other</strong> ({otherPipelines.length})
                      </div>
                    )}
                    {otherPipelines.map(renderPipelineRow)}
                  </>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      {!pipelineSummary?.steps?.length && <div className="pipeline-hint">Start a pipeline to see step status and logs here.</div>}

      <div className="pipeline-outputs">
        <div className="pipeline-subtitle">Inference outputs</div>
        <div
          className="pipeline-output-path"
          onClick={() => setIsOutputsExpanded(!isOutputsExpanded)}
          style={{
            cursor: 'pointer',
            userSelect: 'none',
            position: 'relative',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: '0.75rem',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem', flex: 1 }}>
            <span style={{ fontSize: '0.9rem' }}>{isOutputsExpanded ? '▼' : '▶'}</span>
            <strong>Path:</strong> {inferenceOutputs?.base_dir || '-'}
            {inferenceOutputs?.exists && (
              <span style={{ fontSize: '0.85rem', color: '#666' }}>({inferenceOutputs.items?.length || 0} items)</span>
            )}
          </div>
          {isOutputsExpanded && inferenceOutputs?.exists && (
            <ul className="pipeline-outputs-list" style={{ marginTop: '0.75rem' }}>
              {(inferenceOutputs.items || []).slice(0, 200).map((it) => {
                const isExpanded = expandedOutputItems.has(it.path);
                return (
                  <li key={it.path} className="pipeline-output-item">
                    <div
                      className="pipeline-output-header"
                      onClick={(e) => {
                        e.stopPropagation();
                        const newExpanded = new Set(expandedOutputItems);
                        if (isExpanded) newExpanded.delete(it.path);
                        else newExpanded.add(it.path);
                        setExpandedOutputItems(newExpanded);
                      }}
                      style={{
                        cursor: 'pointer',
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        gap: '0.75rem',
                      }}
                    >
                      <span className="pipeline-output-name">
                        <span style={{ marginRight: '0.5rem', fontSize: '0.8rem' }}>{isExpanded ? '▼' : '▶'}</span>
                        {it.is_dir ? 'DIR' : 'FILE'}: {it.path}
                      </span>
                      {!it.is_dir && <span className="pipeline-output-size">{Math.round((it.size_bytes || 0) / (1024 * 1024)).toLocaleString()} MB</span>}
                    </div>
                    {isExpanded && (
                      <div
                        className="pipeline-output-details"
                        style={{ marginTop: '0.5rem', paddingLeft: '1.5rem', fontSize: '0.85rem', color: '#666' }}
                      >
                        {it.is_dir ? 'Directory contents' : `File size: ${Math.round((it.size_bytes || 0) / (1024 * 1024)).toLocaleString()} MB`}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          {isOutputsExpanded && !inferenceOutputs?.exists && (
            <div className="pipeline-hint" style={{ marginTop: '0.75rem' }}>
              No inference outputs found yet.
            </div>
          )}
        </div>
      </div>

      <div className="pipeline-outputs">
        <div className="pipeline-subtitle" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem' }}>
          <span>Imageries downloads</span>
          {(imageriesStats.files > 0 || imageriesStats.bytes > 0) && (
            <span style={{ fontSize: '0.85rem', color: '#666', fontWeight: 500 }}>
              {imageriesStats.files} files — {imageriesStats.sizeStr}
            </span>
          )}
        </div>
        <div
          className="pipeline-output-path"
          onClick={() => setisImageriesExpanded(!isImageriesExpanded)}
          style={{
            cursor: 'pointer',
            userSelect: 'none',
            position: 'relative',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: '0.75rem',
          }}
          title="Click to expand/collapse imageries downloads"
        >
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem', flex: 1 }}>
            <span style={{ fontSize: '0.9rem' }}>{isImageriesExpanded ? '▼' : '▶'}</span>
            <strong>Path:</strong> {imageriesBaseDir || '/app/data/sentinel_downloads'}
            {imageriesTree.get('')?.items && (
              <span style={{ fontSize: '0.85rem', color: '#666' }}>({imageriesTree.get('')?.items?.length || 0} items)</span>
            )}
          </div>
          <Button
            onClick={(e) => {
              e.stopPropagation();
              refreshSentinelRoot();
            }}
            variant="secondary"
            size="sm"
            className="btn-mini"
            title="Refresh imageries downloads listing"
          >
            Refresh
          </Button>
        </div>

        {isImageriesExpanded && (
          <div style={{ marginTop: '-0.5rem', marginBottom: '0.5rem' }}>
            {imageriesTree.get('')?.loading && <div className="pipeline-hint">Loading imageries downloads…</div>}
            {imageriesTree.get('')?.error && <div className="pipeline-hint">Error: {imageriesTree.get('')?.error}</div>}

            {Array.isArray(imageriesTree.get('')?.items) && imageriesTree.get('')?.items?.length === 0 && (
              <div className="pipeline-hint" style={{ marginTop: '0.5rem' }}>
                No imageries downloads found yet.
              </div>
            )}

            {Array.isArray(imageriesTree.get('')?.items) && imageriesTree.get('')?.items?.length > 0 && (
              <ul className="pipeline-outputs-list" style={{ marginTop: '0.75rem' }}>
                {(imageriesTree.get('')?.items || []).map((it) => (
                  <ImageriesTreeNode
                    key={it.path}
                    item={it}
                    level={0}
                    expandedItems={sentinelExpandedItems}
                    tree={imageriesTree}
                    onToggle={toggleSentinelExpanded}
                    onDelete={(target) => setSentinelDeleteTarget(target)}
                  />
                ))}
              </ul>
            )}
          </div>
        )}
      </div>

      <h4 class="group-title">Master Pipeline (All Steps)<span class="group-count">(download → preprocess → ML → publish)</span></h4>
      <PipelineSequential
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
        autoRunEnabled={autoRunEnabled}
        setAutoRunEnabled={setAutoRunEnabled}
        disableMasterSchedule={disableMasterSchedule}
        startMasterPipeline={startMasterPipeline}
        pipelineLoading={pipelineLoading}
        onRefreshOutputs={onRefreshOutputs}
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

      <div id={getGroupId('Training Samples')} className="config-group" style={{ marginBottom: 0 }}>
      <h4 className="group-title">Training Samples</h4>
      <div className="pipeline-output-path" style={{ display: 'block' }}>
        {trainingSamplesLoading ? (
          <div className="pipeline-hint">Loading training samples metadata...</div>
        ) : (
          <>
            <div style={{ marginBottom: '0.5rem' }}>
              <strong>Current shapefile:</strong>{' '}
              <code>{trainingSamplesMeta?.path || '-'}</code>
            </div>
            <div className="pipeline-hint" style={{ marginTop: 0 }}>
              Samples: <strong>{trainingSamplesMeta?.count ?? '-'}</strong>
              {trainingSamplesMeta?.label_counts &&
                ` | label 1: ${trainingSamplesMeta.label_counts['1'] || 0}, label 0: ${
                  trainingSamplesMeta.label_counts['0'] || 0
                }`}
            </div>
            <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.75rem', flexWrap: 'wrap' }}>
              <a className="btn btn-secondary" href={`${API_BASE_URL || ''}/api/training-samples/download`} target="_blank" rel="noreferrer">
                Download Current Shapefile
              </a>
              <button className="btn btn-secondary" onClick={onRefreshTrainingSamplesMeta}>
                Refresh Preview
              </button>
              <button className="btn btn-secondary" onClick={toggleTrainingSamplesMap}>
                {showTrainingSamplesMap ? 'Hide Map Preview' : 'Show Map Preview'}
              </button>
              <button className="btn btn-dark-yellow" onClick={() => setShowTrainingSamplesUploadModal(true)}>
                Change Current Shapefile
              </button>
            </div>

            {showTrainingSamplesMap && (
              <div style={{ marginTop: '0.75rem' }}>
                {trainingSamplesMapLoading ? (
                  <div className="pipeline-hint">Loading vector layer...</div>
                ) : (trainingSamplesMeta?.geojson || trainingSamplesGeojson) ? (
                  <iframe
                    title="training-samples-vector-map"
                    srcDoc={buildTrainingSamplesMapSrcDoc(trainingSamplesMeta?.geojson || trainingSamplesGeojson)}
                    className="samples-map-iframe"
                  />
                ) : (
                  <div className="pipeline-hint">No vector data available for preview.</div>
                )}
              </div>
            )}
          </>
        )}
      </div>

      </div>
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
