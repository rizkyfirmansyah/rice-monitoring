import React, { useState } from "react";
import Select from "react-select";
import { Button, Card, Form, Modal } from "react-bootstrap";
import {
    monthOptions,
    monthsSelectOptions,
    allMonthsValue,
    formatDateTimeWithTZ,
    MIN_FREQUENCY_DAYS,
    clampFrequencyDays,
} from "./utils";

export default function PipelineSequential({
    pipelineSummary,
    pipelineLogs,
    fetchJobLogs,
    step1Pipeline,
    step2Pipeline,
    step3Pipeline,
    pipelineRequest,
    setPipelineRequest,
    selectedStep1JobId,
    pipeline,
    pipelineLoading,
    step1Loading,
    step2Loading,
    step3Loading,
    geoserverPublishing,
    geoserverEnabled,
    hasPublishableInferenceTifs,
    onRefreshOutputs,
    districts,
    districtsLoading,
    autoSaveConfigUpdates,
    slugifyAoiNames,
    scheduleTime,
    setScheduleTime,
    scheduleTimezone,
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
    step1Completed,
    step2Completed,
    step3Completed,
    setShowCleanupConfirm,
    setCleanupToCancel,
    setShowStep2Confirm,
}) {
    const [showStep3Confirm, setShowStep3Confirm] = useState(false);
    const canRunStep3 = step3Enabled && !step3Loading && (availableStep2JobIds.length === 0 || selectedStep2JobId);

    return (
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
            <div className="pipeline-hint w-100" style={{ marginBottom: '0.35rem' }}>
              <strong>Sentinel-2 L2A</strong> is not selected by default — add <strong>S2</strong> here only when you want L2A granules for the BOA NDVI path for rice classification.
            </div>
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
                const hasS2 = values.includes('s2');
                setPipelineRequest((prev) => ({
                  ...prev,
                  collection: values,
                  s2_l2a_ndvi_enabled: hasS2,
                }));
              }}
              options={[
                { value: 's1', label: 'Sentinel-1 (S1)' },
                { value: 's2', label: 'Sentinel-2 L2A products (S2) — required for BOA NDVI stacks below' },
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
                  if (frequencyLocked) return;
                  const clamped = clampFrequencyDays(pipelineRequest.frequency);
                  if (Number(pipelineRequest.frequency) !== clamped) {
                    setPipelineRequest((prev) => ({ ...prev, frequency: clamped }));
                  }
                  applyMasterSchedule();
                }}
                min={MIN_FREQUENCY_DAYS}
                step="1"
                style={{ width: '140px' }}
                title={`Scheduler repeat interval in days (minimum ${MIN_FREQUENCY_DAYS})`}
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
                Applies to auto schedule interval (minimum {MIN_FREQUENCY_DAYS} days)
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
                Uses <strong>Frequency (days)</strong> above (every {clampFrequencyDays(pipelineRequest.frequency)} days)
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

          <div className="pipeline-control mt-2">

            <Card className="pipeline-s2-l2a-card border-primary shadow-sm mb-3">
              <Card.Header className="bg-primary bg-opacity-10 border-primary py-2 px-3">
                <Card.Title as="h6" className="mb-0 text-primary fw-semibold">
                  Sentinel-2 L2A — BOA NDVI
                </Card.Title>
                <Card.Subtitle className="text-muted small mt-1 mb-0">
                  Separate from HLS: per-scene cloud-masked NDVI and monthly composites under{' '}
                  <code className="small">s2_l2a_ndvi/</code>
                </Card.Subtitle>
              </Card.Header>
              <Card.Body className="py-3 px-3">
                <div className="pipeline-checkbox mb-0">
                  <label title="Sentinel-2 L2A BOA reflectance: per-scene cloud-masked NDVI and monthly min/median/max composites under data/s2_l2a_ndvi/.">
                    <input
                      className="me-2"
                      type="checkbox"
                      checked={!!pipelineRequest.s2_l2a_ndvi_enabled}
                      onChange={(e) =>
                        setPipelineRequest((prev) => ({ ...prev, s2_l2a_ndvi_enabled: e.target.checked }))
                      }
                    />
                    Enable processing — masked scenes + temporal composites (min / median / max)
                  </label>
                </div>
                {pipelineRequest.s2_l2a_ndvi_enabled &&
                  !(Array.isArray(pipelineRequest.collection) ? pipelineRequest.collection : []).some(
                    (c) => String(c).toLowerCase() === 's2'
                  ) && (
                    <div className="alert alert-warning py-2 px-3 mb-0 mt-3 small" role="alert">
                      Add <strong>S2</strong> to Collection and run Step 1 so L2A granules exist under{' '}
                      <code>sentinel_downloads/s2/</code>.
                    </div>
                  )}
              </Card.Body>
            </Card>
          </div>

          <div className="pipeline-control-row pipeline-checkbox">
            <Form.Check
              type="switch"
              id="pipeline-hls-preprocessing-switch"
              className="mb-0"
              title="HLS S30/L30/ECO: mosaic, indices, merge, and count_valid (existing RS-mapper path)."
              label="HLS (S30 / L30 / ECOSTRESS) → mosaic, indices, merge, temporal valid-values stack"
              checked={pipelineRequest.hls_preprocessing_enabled !== false}
              onChange={(e) =>
                setPipelineRequest((prev) => ({ ...prev, hls_preprocessing_enabled: e.target.checked }))
              }
            />
          </div>

          <div className="pipeline-control-row pipeline-checkbox">
            <Form.Check
              type="switch"
              id="pipeline-auto-run-switch"
              className="mb-0"
              title="When enabled, the master pipeline can repeat on a schedule (time + frequency above). Run Automatically (all steps) also requires this to be on."
              label="Run master pipeline on a schedule (cron / auto-run)"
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
            <div className="pipeline-hint ms-5 mt-0">
              Uses <strong>Frequency (days)</strong> and <strong>Schedule time</strong> above. Disabling this turns off
              scheduled repeats; individual Step 1–3 buttons still work.
            </div>
          </div>

          <div className="pipeline-control-row pipeline-checkbox">
            <Form.Check
              type="switch"
              id="pipeline-include-training-switch"
              className="mb-0"
              label="Include training step (optional; use for scheduled model refresh)"
              checked={pipelineRequest.include_training !== false}
              onChange={(e) => setPipelineRequest((prev) => ({ ...prev, include_training: e.target.checked }))}
            />
          </div>

          <div className="pipeline-control-row pipeline-checkbox">
            <Form.Check
              type="switch"
              id="pipeline-cleanup-raw-switch"
              title="When enabled, the server will delete raw/intermediate data and downloaded imagery after a successful run (typically after publish)."
              className="mb-0"
              label="Sanity cleanup (delete raw/intermediate + downloaded imagery after successful publish)"
              checked={pipelineRequest.cleanup_raw !== false}
              onChange={(e) => {
                if (e.target.checked) {
                  setCleanupToCancel(true);
                  setShowCleanupConfirm(true);
                  return;
                }
                setPipelineRequest((prev) => ({ ...prev, cleanup_raw: false }));
              }}
            />
          </div>

          <div className="pipeline-actions">
            <Button
              onClick={startMasterPipeline}
              variant="primary"
              disabled={pipelineLoading || !autoRunEnabled}
              title={!autoRunEnabled ? 'Enable “Run master pipeline on a schedule (cron / auto-run)” first' : ''}
            >
              {pipelineLoading ? 'Starting...' : 'Run Automatically (all steps)'}
            </Button>
          </div>

          <div className="pipeline-hint" style={{ marginTop: '0.5rem' }}>
            <div>
              <strong>Run Automatically (all steps)</strong> executes sequentially (Step 1 → Step 2 → Step 3 → Step 4) and arms cron runs.
            </div>
            <div>
              <strong>Auto schedule:</strong> {scheduleTime} every {clampFrequencyDays(pipelineRequest.frequency)} days ({scheduleTimezone})
              {scheduleNextRunTime ? ` • next: ${formatDateTimeWithTZ(scheduleNextRunTime, displayTimezone)}` : ''}
              {scheduleLocked ? '' : ' • not applied yet'}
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
        
        <h4 class="group-title">Sequential Pipeline Steps</h4>
        <div className="pipeline-steps-sequential">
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
                <Button
                  onClick={() => setShowStep3Confirm(true)}
                  variant="primary"
                  className="btn-step"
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
                    opacity: canRunStep3 ? 1 : 0.5,
                    cursor:
                      canRunStep3 ? 'pointer' : 'not-allowed',
                  }}
                >
                  {step3Loading ? 'Running...' : step3Completed ? '✓ Completed (Re-run)' : 'Run Step 3'}
                </Button>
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
          <Modal
            show={showStep3Confirm}
            onHide={() => setShowStep3Confirm(false)}
            centered
          >
            <Modal.Header closeButton>
              <Modal.Title>{step3Completed ? 'Re-run Step 3?' : 'Run Step 3?'}</Modal.Title>
            </Modal.Header>
            <Modal.Body>
              <div>
                {step3Completed
                  ? 'This will run rice inference again using the selected Step 2 output.'
                  : 'This will start rice inference using the selected Step 2 output.'}
              </div>
              <div className="text-muted small mt-2">
                Make sure the correct Step 2 Job ID is selected before continuing.
              </div>
            </Modal.Body>
            <Modal.Footer>
              <Button variant="secondary" onClick={() => setShowStep3Confirm(false)}>
                Cancel
              </Button>
              <Button
                variant="primary"
                onClick={() => {
                  setShowStep3Confirm(false);
                  runStep3();
                }}
              >
                {step3Completed ? 'Confirm Re-run Step 3' : 'Confirm Run Step 3'}
              </Button>
            </Modal.Footer>
          </Modal>
      </div>
      
    );
}
