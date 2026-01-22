import React, { useEffect, useMemo, useState } from 'react';
import Select from 'react-select';
import axios from 'axios';
import ModalPanel, { ModalSection, ModalSubtext } from './ModalPanel';

import { API_BASE_URL } from './utils';

export default function PipelinePanel({
  getGroupId,
  pipelineId,
  pipelineSummary,
  pipeline,
  pipelineLoading,
  recentPipelines,
  step1Pipeline,
  step2Pipeline,
  step3Pipeline,
  step1Loading,
  step2Loading,
  step3Loading,
  geoserverPublishing,
  geoserverEnabled,
  hasPublishableInferenceTifs,
  inferenceOutputs,
  deletingOutputs,
  onRefreshOutputs,
  pipelineRequest,
  setPipelineRequest,
  districts,
  districtsLoading,
  autoSaveConfigUpdates,
  slugifyAoiNames,
  scheduleTime,
  setScheduleTime,
  scheduleTimezone,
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
  publishToGeoServer,
  availableStep1JobIds,
  availableStep2JobIds,
  availableStep3JobIds,
  selectedStep1JobId,
  setSelectedStep1JobId,
  selectedStep2JobId,
  setSelectedStep2JobId,
  selectedStep3JobId,
  setSelectedStep3JobId,
  step2Enabled,
  step3Enabled,
  pipelineLogs,
  fetchJobLogs,
  cancelingPipelineId,
  onCancelPipeline,
}) {
  const [expandedOutputItems, setExpandedOutputItems] = useState(new Set());
  const [isOutputsExpanded, setIsOutputsExpanded] = useState(false);
  const [isImageriesExpanded, setisImageriesExpanded] = useState(false);
  const [isPipelinesExpanded, setIsPipelinesExpanded] = useState(false);
  const [expandedPipelineItems, setExpandedPipelineItems] = useState(new Set());
  const [showStep2Confirm, setShowStep2Confirm] = useState(false);
  const [showCleanupConfirm, setShowCleanupConfirm] = useState(false);
  const [imageriesTree, setimageriesTree] = useState(() => new Map());
  const [sentinelExpandedItems, setSentinelExpandedItems] = useState(() => new Set());
  const [imageriesBaseDir, setimageriesBaseDir] = useState('');
  const [sentinelDeleteTarget, setSentinelDeleteTarget] = useState(null);
  const [sentinelDeleteBusy, setSentinelDeleteBusy] = useState(false);
  const [showCancelPipelineConfirm, setShowCancelPipelineConfirm] = useState(false);
  const [pipelineToCancel, setPipelineToCancel] = useState(null);

  const monthOptions = useMemo(
    () => [
      { value: 1, label: '1 - January' },
      { value: 2, label: '2 - February' },
      { value: 3, label: '3 - March' },
      { value: 4, label: '4 - April' },
      { value: 5, label: '5 - May' },
      { value: 6, label: '6 - June' },
      { value: 7, label: '7 - July' },
      { value: 8, label: '8 - August' },
      { value: 9, label: '9 - September' },
      { value: 10, label: '10 - October' },
      { value: 11, label: '11 - November' },
      { value: 12, label: '12 - December' },
    ],
    []
  );
  const allMonthsValue = useMemo(() => Array.from({ length: 12 }, (_, i) => i + 1), []);
  const monthsSelectOptions = useMemo(
    () => [
      { label: 'Quick pick', options: [{ value: '__ALL_MONTHS__', label: 'All months (1–12)' }] },
      { label: 'Months', options: monthOptions },
    ],
    [monthOptions]
  );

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
    const supported = new Set(['HLSS30', 'HLSL30', 'ECO_L2T_STARS', 'S1']);
    const willProcess = normalized.filter((c) => supported.has(c));
    const willSkip = normalized.filter((c) => !supported.has(c));
    return { normalized, willProcess, willSkip };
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
  const otherPipelines = useMemo(
    () => sortedRecentPipelines.filter((p) => !['running', 'completed'].includes(String(p?.status || '').toLowerCase())),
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
    const createdAt = p?.created_at ? new Date(p.created_at).toLocaleString() : '-';
    const completedAt = p?.completed_at ? new Date(p.completed_at).toLocaleString() : null;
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

  const handleConfirmCancel = () => {
    if (!pipelineToCancel?.id) return;
    console.debug('Cancelling pipeline', pipelineToCancel.id);
    onCancelPipeline(pipelineToCancel.id);
    setShowCancelPipelineConfirm(false);
    setPipelineToCancel(null);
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

  return (
    <div id={getGroupId('Master Pipeline')} className="config-group pipeline-group">
      {showStep2Confirm && (
        <div
          className="pipeline-modal-backdrop"
          onClick={(event) => {
            if (event.target === event.currentTarget) {
              setShowStep2Confirm(false);
            }
          }}
        >
          <div className="pipeline-modal">
            <div className="pipeline-modal-title">Confirm Step 2: RS Preprocessing</div>
            <div className="pipeline-modal-body">
              <div className="pipeline-modal-section">
                <strong>Selected collections</strong>
                <div className="pipeline-modal-pills">
                  {step2Selection.normalized.map((c) => (
                    <span key={c} className="pipeline-modal-pill">
                      {c}
                    </span>
                  ))}
                </div>
              </div>
              <div className="pipeline-modal-section">
                <strong>Will process (Step 2 supported)</strong>
                <div className="pipeline-modal-pills">
                  {step2Selection.willProcess.length > 0 ? (
                    step2Selection.willProcess.map((c) => (
                      <span key={c} className="pipeline-modal-pill supported">
                        {c}
                      </span>
                    ))
                  ) : (
                    <span className="pipeline-modal-pill muted">None</span>
                  )}
                </div>
              </div>
              <div className="pipeline-modal-section">
                <strong>Will skip (not yet supported)</strong>
                <div className="pipeline-modal-pills">
                  {step2Selection.willSkip.length > 0 ? (
                    step2Selection.willSkip.map((c) => (
                      <span key={c} className="pipeline-modal-pill unsupported">
                        {c}
                      </span>
                    ))
                  ) : (
                    <span className="pipeline-modal-pill muted">None</span>
                  )}
                </div>
              </div>
              {selectedStep1JobId && (
                <div className="pipeline-modal-section">
                  <strong>Step 1 job</strong>
                  <div className="pipeline-modal-subtext">{selectedStep1JobId}</div>
                </div>
              )}
            </div>
            <div className="pipeline-modal-actions">
              <button className="btn btn-secondary" onClick={() => setShowStep2Confirm(false)}>
                Cancel
              </button>
              <button
                className="btn btn-primary"
                onClick={() => {
                  setShowStep2Confirm(false);
                  runStep2();
                }}
              >
                Confirm & Run Step 2
              </button>
            </div>
          </div>
        </div>
      )}
      {showCleanupConfirm && (
        <div
          className="pipeline-modal-backdrop"
          onClick={(event) => {
            if (event.target === event.currentTarget) {
              setShowCleanupConfirm(false);
            }
          }}
        >
          <div className="pipeline-modal">
            <div className="pipeline-modal-title">Confirm Sanity Cleanup</div>
            <div className="pipeline-modal-body">
              <div className="pipeline-modal-section">
                This will delete downloaded imagery and intermediate data after a successful publish. This cannot be undone.
              </div>
            </div>
            <div className="pipeline-modal-actions">
              <button className="btn btn-secondary" onClick={() => setShowCleanupConfirm(false)}>
                Cancel
              </button>
              <button
                className="btn btn-primary"
                onClick={() => {
                  setShowCleanupConfirm(false);
                  setPipelineRequest((prev) => ({ ...prev, cleanup_raw: true }));
                }}
              >
                Enable Cleanup
              </button>
            </div>
          </div>
        </div>
      )}
      {sentinelDeleteTarget && (
        <div
          className="pipeline-modal-backdrop"
          onClick={(event) => {
            if (event.target === event.currentTarget && !sentinelDeleteBusy) {
              setSentinelDeleteTarget(null);
            }
          }}
        >
          <div className="pipeline-modal">
            <div className="pipeline-modal-title">Confirm Delete (Imageries downloads)</div>
            <div className="pipeline-modal-body">
              <div className="pipeline-modal-section">
                This will permanently delete{' '}
                <strong>{sentinelDeleteTarget?.is_dir ? 'the folder' : 'the file'}</strong>:
                <div className="pipeline-modal-subtext">{sentinelDeleteTarget?.path}</div>
              </div>
              <div className="pipeline-modal-section">This action cannot be undone.</div>
            </div>
            <div className="pipeline-modal-actions">
              <button className="btn btn-secondary" onClick={() => setSentinelDeleteTarget(null)} disabled={sentinelDeleteBusy}>
                Cancel
              </button>
              <button
                className="btn btn-primary pipeline-output-delete-btn"
                onClick={() => deleteSentinelItem(sentinelDeleteTarget?.path)}
                disabled={sentinelDeleteBusy}
              >
                {sentinelDeleteBusy ? 'Deleting...' : '🗑️ Delete'}
              </button>
            </div>
          </div>
        </div>
      )}
      <h3 className="group-title">
        Master Pipeline (All Steps)
        <span className="group-count">(download → preprocess → ML → publish)</span>
      </h3>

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
                  Running: {runningPipelines.length} • Completed: {completedPipelines.length} • Other: {otherPipelines.length}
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
        <div className="pipeline-subtitle">Imageries downloads</div>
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
          <button
            onClick={(e) => {
              e.stopPropagation();
              refreshSentinelRoot();
            }}
            className="btn btn-secondary btn-mini"
            title="Refresh imageries downloads listing"
          >
            Refresh
          </button>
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

      <div className="pipeline-panel">
        <div className="pipeline-controls">
          <div className="pipeline-control-row">
            <label className="pipeline-label">AOI (Area of Interest)</label>
            <Select
              isMulti
              isDisabled={districtsLoading}
              isLoading={districtsLoading}
              options={[
                { value: '__GROUP_BALI__', label: 'Bali', isDisabled: true },
                { value: '__ALL_AOI__', label: 'Bali (All regions)' },
                { value: '__GROUP_DISTRICTS__', label: 'Districts', isDisabled: true },
                ...districts.map((district) => ({ value: district, label: district })),
              ]}
              value={(() => {
                const selected = Array.isArray(pipelineRequest.aoi) ? pipelineRequest.aoi : [];
                if (districts.length > 0 && selected.length === districts.length) {
                  return [{ value: '__ALL_AOI__', label: 'Bali (All regions)' }];
                }
                return selected.map((aoi) => ({ value: aoi, label: aoi }));
              })()}
              onChange={(selected) => {
                const values = selected ? selected.map((option) => option.value) : [];
                if (values.includes('__ALL_AOI__')) {
                  const allValues = [...districts];
                  setPipelineRequest((prev) => ({ ...prev, aoi: allValues }));

                  const aoiSlug = slugifyAoiNames(allValues);
                  autoSaveConfigUpdates(
                    {
                      BALI_AOI_NAMES: allValues.join(', '),
                      AOI_SLUG: aoiSlug,
                    },
                    `AOI updated: ${allValues.join(', ')} (AOI_SLUG=${aoiSlug})`
                  );
                  return;
                }
                setPipelineRequest((prev) => ({ ...prev, aoi: values }));

                const aoiSlug = slugifyAoiNames(values);
                autoSaveConfigUpdates(
                  {
                    BALI_AOI_NAMES: values.join(', '),
                    AOI_SLUG: aoiSlug,
                  },
                  `AOI updated: ${values.join(', ')} (AOI_SLUG=${aoiSlug})`
                );
              }}
              placeholder={
                districtsLoading ? 'Loading districts...' : districts.length === 0 ? 'No districts found' : 'Select districts...'
              }
              className="pipeline-input"
              classNamePrefix="select"
              styles={{
                control: (base) => ({ ...base, minHeight: '38px' }),
                menu: (base) => ({ ...base, zIndex: 9999 }),
              }}
            />
          </div>

          <div className="pipeline-control-row">
            <label className="pipeline-label">Collection</label>
            <Select
              isMulti
              value={
                Array.isArray(pipelineRequest.collection)
                  ? pipelineRequest.collection.map((c) => ({
                      value: c,
                      label:
                        c === 's1'
                          ? 'Sentinel-1 (S1)'
                          : c === 's2'
                          ? 'Sentinel-2 (S2)'
                          : c === 'HLSS30'
                          ? 'HLS Sentinel-30 (HLSS30)'
                          : c === 'HLSL30'
                          ? 'HLS Landsat-30 (HLSL30)'
                          : c === 'ECO_L2T_STARS'
                          ? 'ECOSTRESS (ECO_L2T_STARS)'
                          : c,
                    }))
                  : [{ value: pipelineRequest.collection || 's1', label: 'Sentinel-1 (S1)' }]
              }
              onChange={(selectedOptions) => {
                const values = selectedOptions ? selectedOptions.map((opt) => opt.value) : ['s1'];
                setPipelineRequest((prev) => ({ ...prev, collection: values }));
              }}
              options={[
                { value: 's1', label: 'Sentinel-1 (S1)' },
                { value: 's2', label: 'Sentinel-2 (S2)' },
                { value: 'HLSS30', label: 'HLS Sentinel-30 (HLSS30)' },
                { value: 'HLSL30', label: 'HLS Landsat-30 (HLSL30)' },
                { value: 'ECO_L2T_STARS', label: 'ECOSTRESS (ECO_L2T_STARS)' },
              ]}
              className="pipeline-input"
              classNamePrefix="select"
              styles={{
                control: (base) => ({ ...base, minHeight: '38px' }),
                menu: (base) => ({ ...base, zIndex: 9999 }),
              }}
            />
          </div>

          <div className="pipeline-control-row">
            <label className="pipeline-label">Years</label>
            <Select
              value={(() => {
                const yearValue = String(pipelineRequest.years || '').trim();
                return yearValue ? { value: yearValue, label: yearValue } : null;
              })()}
              onChange={(selectedOption) => {
                const yearValue = selectedOption ? selectedOption.value : '';
                setPipelineRequest((prev) => ({ ...prev, years: yearValue }));
              }}
              options={(() => {
                const currentYear = new Date().getFullYear();
                const years = [];
                for (let year = currentYear; year >= 2017; year--) {
                  years.push({ value: String(year), label: String(year) });
                }
                return years;
              })()}
              className="pipeline-input"
              classNamePrefix="select"
              placeholder="Select year (optional)"
              isClearable
              styles={{
                control: (base) => ({ ...base, minHeight: '38px' }),
                menu: (base) => ({ ...base, zIndex: 9999 }),
              }}
            />
          </div>

          <div className="pipeline-control-row">
            <label className="pipeline-label">Months</label>
            <Select
              isMulti
              closeMenuOnSelect={false}
              value={(() => {
                const months = Array.isArray(pipelineRequest.months) ? pipelineRequest.months : [];
                if (months.length === 12 && months.every((m, i) => m === allMonthsValue[i])) {
                  return [{ value: '__ALL_MONTHS__', label: 'All months (1–12)' }];
                }
                return months.map((m) => monthOptions.find((opt) => opt.value === m)).filter(Boolean);
              })()}
              onChange={(selectedOptions) => {
                const values = selectedOptions ? selectedOptions.map((opt) => opt.value) : [];
                if (values.includes('__ALL_MONTHS__')) {
                  setPipelineRequest((prev) => ({ ...prev, months: allMonthsValue }));
                  return;
                }
                const monthNums = values
                  .map((v) => (typeof v === 'number' ? v : parseInt(String(v), 10)))
                  .filter((n) => Number.isFinite(n) && n >= 1 && n <= 12);
                setPipelineRequest((prev) => ({ ...prev, months: monthNums }));
              }}
              options={monthsSelectOptions}
              className="pipeline-input"
              classNamePrefix="select"
              placeholder="Select months (optional)"
              isClearable
              styles={{
                control: (base) => ({ ...base, minHeight: '38px' }),
                menu: (base) => ({ ...base, zIndex: 9999 }),
              }}
            />
          </div>

          <div className="pipeline-control-row">
            <label className="pipeline-label">Sentinel Option</label>
            <Select
              value={{ value: pipelineRequest.sentinel_option, label: pipelineRequest.sentinel_option }}
              onChange={(option) => setPipelineRequest((prev) => ({ ...prev, sentinel_option: option.value }))}
              options={[
                { value: 'fetch', label: 'fetch' },
                { value: 'metadata', label: 'metadata' },
              ]}
              className="pipeline-input"
              classNamePrefix="select"
              styles={{
                control: (base) => ({ ...base, minHeight: '38px' }),
                menu: (base) => ({ ...base, zIndex: 9999 }),
              }}
            />
          </div>

          <div className="pipeline-control-row">
            <label className="pipeline-label">Frequency (days)</label>
            <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', width: '100%' }}>
              <input
                type="number"
                className="pipeline-input"
                value={pipelineRequest.frequency}
                disabled={frequencyLocked}
                onChange={(e) => setPipelineRequest((prev) => ({ ...prev, frequency: e.target.value }))}
                onBlur={() => {
                  if (!frequencyLocked) applyMasterSchedule();
                }}
                min="1"
                style={{ width: '140px' }}
                title="Scheduler repeat interval in days"
              />
              {frequencyLocked ? (
                <button
                  type="button"
                  className="btn btn-secondary btn-mini"
                  onClick={() => setFrequencyLocked(false)}
                  disabled={scheduleSaving}
                  title="Change frequency"
                >
                  Change
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary btn-mini"
                  onClick={applyMasterSchedule}
                  disabled={scheduleSaving}
                  title="Lock and apply schedule frequency"
                >
                  {scheduleSaving ? 'Saving...' : 'Lock & Apply'}
                </button>
              )}
              <span style={{ fontSize: '0.85rem', color: '#666' }}>
                Applies to auto schedule interval
              </span>
            </div>
          </div>

          <div className="pipeline-control-row">
            <label className="pipeline-label">Schedule time (24h)</label>
            <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', width: '100%' }}>
              <input
                type="time"
                className="pipeline-input"
                value={scheduleTime}
                disabled={scheduleLocked}
                onChange={(e) => setScheduleTime(e.target.value)}
                onBlur={() => {
                  if (!scheduleLocked) applyMasterSchedule();
                }}
                style={{ width: '140px' }}
                title={`Master pipeline schedule time (${scheduleTimezone})`}
              />
              <span style={{ fontSize: '0.85rem', color: '#666' }}>
                Uses <strong>Frequency (days)</strong> above (every {Number(pipelineRequest.frequency || 30)} days)
              </span>
              {scheduleLocked ? (
                <button
                  type="button"
                  className="btn btn-secondary btn-mini"
                  onClick={() => setScheduleLocked(false)}
                  disabled={scheduleSaving}
                  title="Change schedule"
                >
                  Change
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary btn-mini"
                  onClick={applyMasterSchedule}
                  disabled={scheduleSaving}
                  title="Lock and apply schedule"
                >
                  {scheduleSaving ? 'Saving...' : 'Lock & Apply'}
                </button>
              )}
            </div>
          </div>

          <div className="pipeline-control-row">
            <label className="pipeline-label">Index</label>
            <Select
              isMulti
              closeMenuOnSelect={false}
              value={(Array.isArray(pipelineRequest.index) ? pipelineRequest.index : [pipelineRequest.index || 'NDVI'])
                .filter(Boolean)
                .map((v) => ({ value: v, label: v }))}
              onChange={(selected) => {
                const values = (selected || []).map((o) => o.value).filter(Boolean);
                // Default to both if cleared
                setPipelineRequest((prev) => ({ ...prev, index: values.length ? values : ['NDVI', 'LSWI'] }));
              }}
              options={[
                { value: 'NDVI', label: 'NDVI' },
                { value: 'LSWI', label: 'LSWI' },
              ]}
              className="pipeline-input"
              classNamePrefix="select"
              styles={{
                control: (base) => ({ ...base, minHeight: '38px' }),
                menu: (base) => ({ ...base, zIndex: 9999 }),
              }}
            />
          </div>

          <div className="pipeline-control-row pipeline-checkbox">
            <label>
              <input
                type="checkbox"
                checked={pipelineRequest.include_training !== false}
                onChange={(e) => setPipelineRequest((prev) => ({ ...prev, include_training: e.target.checked }))}
              />
              Include training step (optional)
            </label>
          </div>

          <div className="pipeline-control-row pipeline-checkbox">
            <label title="Enable the cron job. Run Automatically (all steps) triggers the pipeline immediately.">
              <input
                type="checkbox"
                checked={!!autoRunEnabled}
                onChange={(e) => {
                  const enabled = !!e.target.checked;
                  setAutoRunEnabled(enabled);
                  if (enabled) {
                    applyMasterSchedule();
                  } else {
                    disableMasterSchedule();
                  }
                }}
              />
              Enable cron job (auto-run)
            </label>
          </div>

          <div className="pipeline-control-row pipeline-checkbox">
            <label title="When enabled, the server will delete raw/intermediate data and downloaded imagery after a successful run (typically after publish).">
              <input
                type="checkbox"
                checked={pipelineRequest.cleanup_raw !== false}
                onChange={(e) => {
                  if (e.target.checked) {
                    setShowCleanupConfirm(true);
                    return;
                  }
                  setPipelineRequest((prev) => ({ ...prev, cleanup_raw: false }));
                }}
              />
              Sanity cleanup (delete raw/intermediate + downloaded imagery after successful publish)
            </label>
          </div>

          <div className="pipeline-actions">
            <button onClick={startMasterPipeline} className="btn btn-primary" disabled={pipelineLoading}>
              {pipelineLoading ? 'Starting...' : 'Run Automatically (all steps)'}
            </button>
            <button
              onClick={onRefreshOutputs}
              className="btn btn-secondary"
              title="Refresh inference outputs, pipeline statuses, and available Step 1/2 job IDs"
            >
              Refresh Outputs & Status
            </button>
          </div>

          <div className="pipeline-hint" style={{ marginTop: '0.5rem' }}>
            <div>
              <strong>Run All Steps Now</strong> executes sequentially (Step 1 → Step 2 → Step 3 → Step 4).
            </div>
            <div>
              <strong>Auto schedule:</strong> {scheduleTime} every {Number(pipelineRequest.frequency || 30)} days ({scheduleTimezone})
              {scheduleNextRunTime ? ` • next: ${new Date(scheduleNextRunTime).toLocaleString()}` : ''}
              {scheduleLocked ? '' : ' • not applied yet'}
            </div>
          </div>

          <div className="pipeline-steps-sequential">
            <div className="pipeline-subtitle" style={{ marginTop: '0', marginBottom: '0.75rem' }}>
              Sequential Pipeline Steps
            </div>
            <div className="sequential-steps-container">
              <div className="sequential-step">
                <div className="step-header">
                  <span className="step-number">1</span>
                  <span className="step-name">Sentinel Download</span>
                  {step1Pipeline && (
                    <span className={`step-status status-${step1Pipeline.status?.toLowerCase() || 'pending'}`}>
                      {step1Pipeline.status || 'pending'}
                    </span>
                  )}
                </div>
                <button
                  onClick={runStep1}
                  className="btn btn-primary btn-step"
                  disabled={step1Loading}
                  title={step1Completed ? 'Click to re-run Step 1' : 'Run Sentinel download'}
                >
                  {step1Loading ? 'Running...' : step1Completed ? '✓ Completed (Re-run)' : 'Run Step 1'}
                </button>
              </div>

              <div className="sequential-step">
                <div className="step-header">
                  <span className="step-number">2</span>
                  <span className="step-name">RS Preprocessing</span>
                  {step2Pipeline && (
                    <span className={`step-status status-${step2Pipeline.status?.toLowerCase() || 'pending'}`}>
                      {step2Pipeline.status || 'pending'}
                    </span>
                  )}
                </div>
                {availableStep1JobIds.length > 0 ? (
                  <div style={{ marginBottom: '0.75rem' }}>
                    <label style={{ fontSize: '0.85rem', fontWeight: 500, display: 'block', marginBottom: '0.25rem' }}>
                      Select Step 1 Job ID ({availableStep1JobIds.length} available):
                    </label>
                    <Select
                      value={availableStep1JobIds.find((opt) => opt.value === selectedStep1JobId) || null}
                      onChange={(option) => setSelectedStep1JobId(option ? option.value : null)}
                      options={availableStep1JobIds}
                      className="pipeline-input"
                      classNamePrefix="select"
                      placeholder="Select a Step 1 job ID"
                      isClearable
                      styles={{
                        control: (base) => ({ ...base, minHeight: '32px', fontSize: '0.9rem' }),
                        menu: (base) => ({ ...base, zIndex: 9999 }),
                      }}
                    />
                  </div>
                ) : (
                  step1Completed && (
                    <div style={{ fontSize: '0.85rem', color: '#666', marginBottom: '0.75rem', fontStyle: 'italic' }}>
                      No completed Step 1 jobs found. Click "Refresh Outputs" to load available job IDs.
                    </div>
                  )
                )}
                <button
                  onClick={() => setShowStep2Confirm(true)}
                  className="btn btn-primary btn-step"
                  disabled={step2Loading || !step2Enabled || (availableStep1JobIds.length > 0 && !selectedStep1JobId)}
                  title={
                    !step2Enabled
                      ? 'Complete Step 1 first or refresh outputs'
                      : availableStep1JobIds.length > 0 && !selectedStep1JobId
                      ? 'Please select a Step 1 job ID'
                      : step2Completed
                      ? 'Click to re-run Step 2'
                      : 'Run RS preprocessing'
                  }
                  style={{
                    opacity: step2Enabled && !step2Loading && (availableStep1JobIds.length === 0 || selectedStep1JobId) ? 1 : 0.5,
                    cursor:
                      step2Enabled && !step2Loading && (availableStep1JobIds.length === 0 || selectedStep1JobId) ? 'pointer' : 'not-allowed',
                  }}
                >
                  {step2Loading ? 'Running...' : step2Completed ? '✓ Completed (Re-run)' : 'Run Step 2'}
                </button>
              </div>

              <div className="sequential-step">
                <div className="step-header">
                  <span className="step-number">3</span>
                  <span className="step-name">Rice Inference</span>
                  {step3Pipeline && (
                    <span className={`step-status status-${step3Pipeline.status?.toLowerCase() || 'pending'}`}>
                      {step3Pipeline.status || 'pending'}
                    </span>
                  )}
                </div>
                {availableStep2JobIds.length > 0 ? (
                  <div style={{ marginBottom: '0.75rem' }}>
                    <label style={{ fontSize: '0.85rem', fontWeight: 500, display: 'block', marginBottom: '0.25rem' }}>
                      Select Step 2 Job ID ({availableStep2JobIds.length} available):
                    </label>
                    <Select
                      value={availableStep2JobIds.find((opt) => opt.value === selectedStep2JobId) || null}
                      onChange={(option) => setSelectedStep2JobId(option ? option.value : null)}
                      options={availableStep2JobIds}
                      className="pipeline-input"
                      classNamePrefix="select"
                      placeholder="Select a Step 2 job ID"
                      isClearable
                      styles={{
                        control: (base) => ({ ...base, minHeight: '32px', fontSize: '0.9rem' }),
                        menu: (base) => ({ ...base, zIndex: 9999 }),
                      }}
                    />
                  </div>
                ) : (
                  step2Completed && (
                    <div style={{ fontSize: '0.85rem', color: '#666', marginBottom: '0.75rem', fontStyle: 'italic' }}>
                      No completed Step 2 jobs found. Click "Refresh Outputs" to load available job IDs.
                    </div>
                  )
                )}
                <button
                  onClick={runStep3}
                  className="btn btn-primary btn-step"
                  disabled={step3Loading || !step3Enabled || (availableStep2JobIds.length > 0 && !selectedStep2JobId)}
                  title={
                    !step3Enabled
                      ? 'Complete Step 2 first or refresh outputs'
                      : availableStep2JobIds.length > 0 && !selectedStep2JobId
                      ? 'Please select a Step 2 job ID'
                      : step3Completed
                      ? 'Click to re-run Step 3'
                      : 'Run rice inference'
                  }
                  style={{
                    opacity: step3Enabled && !step3Loading && (availableStep2JobIds.length === 0 || selectedStep2JobId) ? 1 : 0.5,
                    cursor:
                      step3Enabled && !step3Loading && (availableStep2JobIds.length === 0 || selectedStep2JobId) ? 'pointer' : 'not-allowed',
                  }}
                >
                  {step3Loading ? 'Running...' : step3Completed ? '✓ Completed (Re-run)' : 'Run Step 3'}
                </button>
              </div>

              <div className="sequential-step">
                <div className="step-header">
                  <span className="step-number">4</span>
                  <span className="step-name">Publish to GeoServer</span>
                </div>
                {availableStep3JobIds.length > 0 ? (
                  <div style={{ marginBottom: '0.75rem' }}>
                    <label style={{ fontSize: '0.85rem', fontWeight: 500, display: 'block', marginBottom: '0.25rem' }}>
                      Select Step 3 Pipeline ID ({availableStep3JobIds.length} available):
                    </label>
                    <Select
                      value={availableStep3JobIds.find((opt) => opt.value === selectedStep3JobId) || null}
                      onChange={(option) => setSelectedStep3JobId(option ? option.value : null)}
                      options={availableStep3JobIds}
                      className="pipeline-input"
                      classNamePrefix="select"
                      placeholder="Select a Step 3 pipeline ID"
                      isClearable
                      styles={{
                        control: (base) => ({ ...base, minHeight: '32px', fontSize: '0.9rem' }),
                        menu: (base) => ({ ...base, zIndex: 9999 }),
                      }}
                    />
                  </div>
                ) : (
                  step3Completed && (
                    <div style={{ fontSize: '0.85rem', color: '#666', marginBottom: '0.75rem', fontStyle: 'italic' }}>
                      No completed Step 3 pipelines found. Click "Refresh Outputs" to load available pipeline IDs.
                    </div>
                  )
                )}
                <button
                  onClick={publishToGeoServer}
                  className="btn btn-primary btn-step"
                  disabled={geoserverPublishing || !geoserverEnabled || (availableStep3JobIds.length > 0 && !selectedStep3JobId)}
                  title={
                    !geoserverEnabled
                      ? 'Complete Step 3 or ensure a *_class_xgb.tif exists in results/inference (then Refresh Outputs)'
                      : availableStep3JobIds.length > 0 && !selectedStep3JobId
                      ? 'Please select a Step 3 pipeline ID'
                      : 'Publish inference results to GeoServer'
                  }
                  style={{
                    opacity:
                      geoserverEnabled && !geoserverPublishing && (availableStep3JobIds.length === 0 || selectedStep3JobId) ? 1 : 0.5,
                    cursor:
                      geoserverEnabled && !geoserverPublishing && (availableStep3JobIds.length === 0 || selectedStep3JobId)
                        ? 'pointer'
                        : 'not-allowed',
                  }}
                >
                  {geoserverPublishing ? 'Publishing...' : 'Publish to GeoServer'}
                </button>
                {hasPublishableInferenceTifs ? null : null}
              </div>
            </div>
          </div>
        </div>

        {pipeline?.error_message && (
          <div className="pipeline-error">
            <strong>Error:</strong> {pipeline.error_message}
          </div>
        )}

        {pipelineSummary?.steps?.length ? (
          <div className="pipeline-steps">
            <div className="pipeline-subtitle">Steps</div>
            <ul className="pipeline-steps-list">
              {pipelineSummary.steps.map((s, idx) => {
                const r = pipelineSummary.results?.[s.name] || {};
                const jid = r.job_id;
                const st = r.status || (idx === pipelineSummary.currentStep ? 'running' : 'pending');
                return (
                  <li key={s.name} className="pipeline-step">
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
                          <span className="pipeline-logs-count">{Array.isArray(pipelineLogs[jid]) ? pipelineLogs[jid].length : 0} entries</span>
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
        ) : null}
        {showCancelPipelineConfirm && pipelineToCancel && (
          <ModalPanel
            title={`Cancel pipeline ${pipelineToCancel.id}`}
            onClose={() => {
              if (cancelingPipelineId !== null) return;
              setShowCancelPipelineConfirm(false);
              setPipelineToCancel(null);
            }}
            closeOnBackdrop={true}
            disableBackdropClose={cancelingPipelineId !== null}
            actions={
              <>
                <button
                  className="btn btn-secondary"
                  onClick={() => {
                    setShowCancelPipelineConfirm(false);
                    setPipelineToCancel(null);
                  }}
                  disabled={cancelingPipelineId !== null}
                >
                  Close
                </button>
                <button
                  className="btn btn-primary"
                  onClick={handleConfirmCancel}
                  disabled={cancelingPipelineId !== null}
                >
                  {cancelingPipelineId ? 'Cancelling...' : 'Confirm cancel'}
                </button>
              </>
            }
          >
            <ModalSection>
              Are you sure you want to cancel pipeline <strong>{pipelineToCancel.pipeline_name || pipelineToCancel.id}</strong>?
            </ModalSection>
            <ModalSubtext>Only pending/running executions can be cancelled.</ModalSubtext>
          </ModalPanel>
        )}
      </div>
    </div>
  );
}

function ImageriesTreeNode({ item, level, expandedItems, tree, onToggle, onDelete }) {
  const isDir = !!item?.is_dir;
  const relPath = item?.path || '';
  const isExpanded = isDir && expandedItems.has(relPath);
  const entry = tree.get(relPath);
  const children = entry?.items;
  const isLoading = !!entry?.loading;
  const error = entry?.error;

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
          {!isDir && <span className="pipeline-output-size">{Math.round((item?.size_bytes || 0) / (1024 * 1024)).toLocaleString()} MB</span>}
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
