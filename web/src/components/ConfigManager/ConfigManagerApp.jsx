import React, { useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';

import NavSidebar from './NavSidebar';
import PipelinePanel from './PipelinePanel';
import VariablesPanel from './VariablesPanel';
import StorageCleanupPanel from './StorageCleanupPanel';
import AppTabNav from '../AppTabNav';
import { useRole } from '@/context/RoleContext';
import ValidationPage from '@/features/validation/pages/ValidationPage';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { AppToast } from '@/components/ui/app-toast';
import { AlertTriangle, Settings } from 'lucide-react';
import {
  API_BASE_URL,
  filterHiddenVars,
  isHiddenKey,
  groupedVariables,
  parseCsvInts,
  slugifyAoiNames,
  formatMonths,
  formatLogEntry,
  resolveScheduleTimezone,
  convertHhmmBetweenTimezones,
  formatTimezoneLabel,
  MIN_FREQUENCY_DAYS,
  DEFAULT_FREQUENCY_DAYS,
  clampFrequencyDays,
  resolveHlsMergedDir,
  resolveValidValuesNdviCog,
  resolveS2ScenesDir,
  resolveOpticalSource,
} from './utils';
import { DEFAULT_PHENOLOGY_THRESHOLDS } from './PhenologyThresholdCalibration';

const SAFE_WORKER_DEFAULT = 1;
const parseBoolConfig = (value, defaultValue = false) => {
  if (value === undefined || value === null || String(value).trim() === '') return !!defaultValue;
  if (typeof value === 'boolean') return value;
  const v = String(value).trim().toLowerCase();
  if (['1', 'true', 'yes', 'on'].includes(v)) return true;
  if (['0', 'false', 'no', 'off'].includes(v)) return false;
  return !!defaultValue;
};

const ConfigManagerApp = () => {
  const { activeTab, isAdmin } = useRole();
  const [variables, setVariables] = useState({});
  const [schema, setSchema] = useState({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState({ type: '', text: '' });
  const [showToast, setShowToast] = useState(false);
  const [editing, setEditing] = useState({});
  const [activeGroup, setActiveGroup] = useState(null);
  const [showMobileNav, setShowMobileNav] = useState(false);
  const [showResetConfirm, setShowResetConfirm] = useState(false);
  const [showSaveConfirm, setShowSaveConfirm] = useState(false);

  // Master pipeline UI state
  const [pipelineRequest, setPipelineRequest] = useState({
    include_training: false,
    schedule_from_this_run: true,
    aoi: [],
    years: String(new Date().getFullYear()),
    months: [new Date().getMonth() + 1],
    sentinel_option: 'fetch',
    sensor: 'sentinel30',
    frequency: DEFAULT_FREQUENCY_DAYS,
    index: ['NDVI', 'LSWI'],
    // Default Step 1: S1 + HLS optical tiles. Sentinel-2 L2A (s2) and ECOSTRESS are opt-in in Collection.
    collection: ['s1', 'HLSS30', 'HLSL30'],
    hls_preprocessing_enabled: true,
    s2_l2a_ndvi_enabled: false,
    time_bounds: null,
    cleanup_raw: false,
    ts_max_workers: SAFE_WORKER_DEFAULT,
    infer_max_workers: SAFE_WORKER_DEFAULT,
    infer_slice_cpu_threads: 1,
    infer_model_n_jobs: 1,
    phenology_processing_enabled: false,
    phenology_step3_rice_extent_tif: '',
    phenology_composite_days: 30,
    phenology_composite_agg: 'median',
    phenology_thresholds: { ...DEFAULT_PHENOLOGY_THRESHOLDS },
  });
  const [pipelineId, setPipelineId] = useState(null);
  const [pipeline, setPipeline] = useState(null);
  const [pipelineLoading, setPipelineLoading] = useState(false);
  const [pipelineLogs, setPipelineLogs] = useState({});
  const [recentPipelines, setRecentPipelines] = useState([]); // last N pipelines from /api/pipelines
  const [inferenceOutputs, setInferenceOutputs] = useState({ exists: false, base_dir: '', items: [] });
  const [phenologyOutputs, setPhenologyOutputs] = useState({ exists: false, base_dir: '', items: [] });
  const [districts, setDistricts] = useState([]);
  const [districtsLoading, setDistrictsLoading] = useState(false);
  const [geoserverPublishing, setGeoserverPublishing] = useState(false);
  const [deletingOutputs, setDeletingOutputs] = useState(false);
  const [trainingSamplesMeta, setTrainingSamplesMeta] = useState(null);
  const [trainingSamplesLoading, setTrainingSamplesLoading] = useState(false);
  const [trainingSamplesUploadFile, setTrainingSamplesUploadFile] = useState(null);
  const [trainingSamplesUploading, setTrainingSamplesUploading] = useState(false);

  // Master pipeline schedule
  // scheduleTime is shown/edited in the user's locale timezone (browser or DISPLAY_TIMEZONE).
  // Backend stores HH:MM in MASTER_PIPELINE_CRON_TIMEZONE (usually UTC); we convert on load/save.
  const [scheduleTime, setScheduleTime] = useState('01:00');
  const [scheduleBackendTime, setScheduleBackendTime] = useState('01:00');
  const [scheduleBackendTimezone, setScheduleBackendTimezone] = useState('UTC');
  const [scheduleNextRunTime, setScheduleNextRunTime] = useState(null);
  const [scheduleCheckpoint, setScheduleCheckpoint] = useState(null);
  const [scheduleNextWindow, setScheduleNextWindow] = useState(null);
  const [scheduleLocked, setScheduleLocked] = useState(true);
  const [scheduleSaving, setScheduleSaving] = useState(false);
  const [frequencyLocked, setFrequencyLocked] = useState(true);
  const [autoRunEnabled, setAutoRunEnabled] = useState(true);
  const [cancelingPipelineId, setCancelingPipelineId] = useState(null);

  // Individual step pipelines
  const [step1Pipeline, setStep1Pipeline] = useState(null);
  const [step2Pipeline, setStep2Pipeline] = useState(null);
  const [step3Pipeline, setStep3Pipeline] = useState(null);
  const [step4Pipeline, setStep4Pipeline] = useState(null);
  const [step1Loading, setStep1Loading] = useState(false);
  const [step2Loading, setStep2Loading] = useState(false);
  const [step3Loading, setStep3Loading] = useState(false);
  const [step4Loading, setStep4Loading] = useState(false);
  const aoiAutoSaveTimerRef = useRef(null);

  // Job ID selection for steps 2 and 3
  const [availableStep1JobIds, setAvailableStep1JobIds] = useState([]);
  const [availableStep2JobIds, setAvailableStep2JobIds] = useState([]);
  const [availableStep3JobIds, setAvailableStep3JobIds] = useState([]);
  const [selectedStep1JobId, setSelectedStep1JobId] = useState(null);
  const [selectedStep2JobId, setSelectedStep2JobId] = useState(null);
  const [selectedStep3JobId, setSelectedStep3JobId] = useState(null);
  // Prefer explicit DISPLAY_TIMEZONE config; otherwise auto-detect from the browser
  // (Asia/Jakarta ≈ UTC+7, Asia/Makassar ≈ UTC+8, etc.).
  const displayTimezone = resolveScheduleTimezone(variables.DISPLAY_TIMEZONE);
  const scheduleTimezone = displayTimezone;
  const scheduleTimezoneLabel = formatTimezoneLabel(scheduleTimezone);

  // Keep the schedule input aligned with locale TZ when DISPLAY_TIMEZONE arrives/changes.
  useEffect(() => {
    if (!scheduleLocked) return;
    setScheduleTime(
      convertHhmmBetweenTimezones(scheduleBackendTime, scheduleBackendTimezone, scheduleTimezone)
    );
  }, [scheduleLocked, scheduleBackendTime, scheduleBackendTimezone, scheduleTimezone]);

  useEffect(() => {
    loadConfig();
    loadSchema();
    loadDistricts();
    loadMasterSchedule();
    loadTrainingSamplesMeta();
    loadPhenologyThresholds();
  }, []);

  useEffect(() => {
    if (message.text) setShowToast(true);
  }, [message.text]);

  // Seed master frequency from VALID_VALUES_FREQUENCY
  // Seed sanity-cleanup toggle from AUTO_CLEANUP_INTERMEDIATE
  useEffect(() => {
    const raw = variables.VALID_VALUES_FREQUENCY;
    if (raw === undefined || raw === null || String(raw).trim() === '') return;
    const clamped = clampFrequencyDays(raw);
    setPipelineRequest((prev) =>
      Number(prev.frequency) === clamped ? prev : { ...prev, frequency: clamped }
    );
  }, [variables.VALID_VALUES_FREQUENCY]);

  useEffect(() => {
    if (!Object.prototype.hasOwnProperty.call(variables, 'AUTO_CLEANUP_INTERMEDIATE')) return;
    const enabled = parseBoolConfig(variables.AUTO_CLEANUP_INTERMEDIATE, false);
    setPipelineRequest((prev) =>
      prev.cleanup_raw === enabled ? prev : { ...prev, cleanup_raw: enabled }
    );
  }, [variables.AUTO_CLEANUP_INTERMEDIATE]);

  const resolveSelectedYears = () => {
    const yearsFromUi = parseCsvInts(pipelineRequest.years);
    if (yearsFromUi && yearsFromUi.length > 0) return yearsFromUi;
    const yearsFromDataYearVar = parseCsvInts(editing.DATA_YEAR ?? variables.DATA_YEAR);
    if (yearsFromDataYearVar && yearsFromDataYearVar.length > 0) return yearsFromDataYearVar;
    return [new Date().getFullYear()];
  };

  const deriveTimeBoundsFromSelections = (years, months) => {
    if (!Array.isArray(years) || years.length === 0) return null;
    const monthsNorm = Array.isArray(months) && months.length > 0
      ? months
      : Array.from({ length: 12 }, (_, i) => i + 1);
    const yearsSorted = years.slice().sort((a, b) => Number(a) - Number(b));
    const monthsSorted = monthsNorm.slice().sort((a, b) => Number(a) - Number(b));
    const startYear = Number(yearsSorted[0]);
    const endYear = Number(yearsSorted[yearsSorted.length - 1]);
    const startMonth = Number(monthsSorted[0]);
    const endMonth = Number(monthsSorted[monthsSorted.length - 1]);
    if (!Number.isFinite(startYear) || !Number.isFinite(endYear)) return null;
    if (!Number.isFinite(startMonth) || !Number.isFinite(endMonth)) return null;
    const lastDay = new Date(endYear, endMonth, 0).getDate();
    return [
      `${String(startYear)}-${String(startMonth).padStart(2, '0')}-01 00:00:00`,
      `${String(endYear)}-${String(endMonth).padStart(2, '0')}-${String(lastDay).padStart(2, '0')} 00:00:00`,
    ];
  };

  const loadTrainingSamplesMeta = async () => {
    try {
      setTrainingSamplesLoading(true);
      const apiUrl = API_BASE_URL || '';
      const response = await axios.get(`${apiUrl}/api/training-samples/preview`, { timeout: 15000 });
      setTrainingSamplesMeta(response.data || null);
    } catch (error) {
      console.error('Failed to load training samples metadata:', error);
      setTrainingSamplesMeta(null);
    } finally {
      setTrainingSamplesLoading(false);
    }
  };

  const loadPhenologyThresholds = async () => {
    try {
      const apiUrl = API_BASE_URL || '';
      const response = await axios.get(`${apiUrl}/api/phenology/thresholds`, { timeout: 10000 });
      const saved = response.data?.thresholds;
      if (!saved || typeof saved !== 'object') return;
      setPipelineRequest((prev) => ({
        ...prev,
        phenology_thresholds: {
          ...DEFAULT_PHENOLOGY_THRESHOLDS,
          ...saved,
        },
      }));
    } catch (error) {
      console.error('Failed to load phenology thresholds:', error);
    }
  };

  const uploadTrainingSamplesZip = async () => {
    if (!trainingSamplesUploadFile) {
      setMessage({ type: 'error', text: 'Please choose a .zip shapefile first.' });
      return false;
    }
    try {
      setTrainingSamplesUploading(true);
      setMessage({ type: '', text: '' });
      const apiUrl = API_BASE_URL || '';
      const formData = new FormData();
      formData.append('file', trainingSamplesUploadFile);
      const response = await axios.post(`${apiUrl}/api/training-samples/upload`, formData, {
        timeout: 120000,
        headers: { 'Content-Type': 'multipart/form-data' },
      });
      const shpPath = response?.data?.shp_path;
      if (shpPath) {
        setEditing((prev) => ({ ...prev, BALI_TRAIN_SAMPLES_SHP: shpPath }));
      }
      setTrainingSamplesUploadFile(null);
      await Promise.all([loadTrainingSamplesMeta(), loadConfig(), loadSchema()]);
      setMessage({
        type: 'success',
        text:
          response?.data?.message ||
          'Training samples uploaded. BALI_TRAIN_SAMPLES_SHP has been updated.',
      });
      setTimeout(() => setMessage({ type: '', text: '' }), 3500);
      return true;
    } catch (error) {
      const detail = error?.response?.data?.detail;
      const errorMsg = error.response
        ? detail || `Server error: ${error.response.status} - ${error.message}`
        : error.code === 'ECONNABORTED'
        ? 'Upload timeout. Please try again.'
        : `Network error: ${error.message}`;
      setMessage({ type: 'error', text: `Failed to upload training samples: ${errorMsg}` });
      console.error('uploadTrainingSamplesZip error:', error);
      return false;
    } finally {
      setTrainingSamplesUploading(false);
    }
  };

  const selectTrainingSamplesDataset = async (shpPath) => {
    const target = String(shpPath || '').trim();
    if (!target) {
      setMessage({ type: 'error', text: 'Please select a shapefile first.' });
      return false;
    }
    try {
      setMessage({ type: '', text: '' });
      const apiUrl = API_BASE_URL || '';
      const response = await axios.post(
        `${apiUrl}/api/training-samples/select`,
        { path: target },
        { timeout: 15000, headers: { 'Content-Type': 'application/json' } }
      );
      setEditing((prev) => ({ ...prev, BALI_TRAIN_SAMPLES_SHP: target }));
      await Promise.all([loadTrainingSamplesMeta(), loadConfig(), loadSchema()]);
      setMessage({
        type: 'success',
        text: response?.data?.message || 'Training samples source updated.',
      });
      setTimeout(() => setMessage({ type: '', text: '' }), 3500);
      return true;
    } catch (error) {
      const detail = error?.response?.data?.detail;
      const errorMsg = error.response
        ? detail || `Server error: ${error.response.status} - ${error.message}`
        : `Network error: ${error.message}`;
      setMessage({ type: 'error', text: `Failed to select training samples: ${errorMsg}` });
      return false;
    }
  };

  const loadMasterSchedule = async () => {
    try {
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.get(`${apiUrl}/api/pipelines/master/schedule`, { timeout: 10000 });
      const data = resp.data || {};
      const backendTz = data.timezone || 'UTC';
      const localTz = resolveScheduleTimezone(variables.DISPLAY_TIMEZONE);
      const backendTime = data.scheduled_time || '01:00';
      // Convert backend wall-clock (usually UTC) → browser/locale timezone for the input.
      setScheduleBackendTime(backendTime);
      setScheduleBackendTimezone(backendTz);
      setScheduleTime(convertHhmmBetweenTimezones(backendTime, backendTz, localTz));
      if (data.interval_days != null) {
        setPipelineRequest((prev) => ({
          ...prev,
          frequency: clampFrequencyDays(data.interval_days),
        }));
      }
      setScheduleNextRunTime(data.next_run_time || null);
      setScheduleCheckpoint(data.checkpoint || null);
      setScheduleNextWindow(data.next_window || null);
      setAutoRunEnabled(data.armed === true || data.enabled === true);
      setScheduleLocked(true);
      setFrequencyLocked(true);
    } catch (e) {
      console.error('Failed to load master pipeline schedule:', e);
      // Fallback: keep a sensible local default (01:00 in locale TZ).
      setScheduleTime('01:00');
      setScheduleBackendTime('01:00');
      setScheduleNextRunTime(null);
      setScheduleCheckpoint(null);
      setScheduleNextWindow(null);
      setScheduleLocked(true);
      setFrequencyLocked(true);
      setAutoRunEnabled(false);
    }
  };

  const applyMasterSchedule = async (opts = {}) => {
    if (!scheduleTime) {
      setMessage({ type: 'error', text: 'Please set a schedule time (HH:MM) first.' });
      return;
    }

    // Clamp frequency to the supported minimum and reflect it back into local state
    // so subsequent step requests pick up the corrected value.
    // Prefer an explicit override (e.g. Sync Cadence dropdown) over stale React state.
    const clamped = clampFrequencyDays(
      opts.frequency != null ? opts.frequency : pipelineRequest.frequency,
      variables.VALID_VALUES_FREQUENCY ?? DEFAULT_FREQUENCY_DAYS
    );
    if (Number(pipelineRequest.frequency) !== clamped) {
      setPipelineRequest((prev) => ({ ...prev, frequency: clamped }));
    }

    try {
      setScheduleSaving(true);
      setMessage({ type: '', text: '' });
      const apiUrl = API_BASE_URL || '';
      const backendTz = scheduleBackendTimezone || 'UTC';
      // Convert locale wall-clock → backend timezone (usually UTC) before saving.
      const backendTime = convertHhmmBetweenTimezones(scheduleTime, scheduleTimezone, backendTz);
      const resp = await axios.post(
        `${apiUrl}/api/pipelines/master/schedule`,
        { scheduled_time: backendTime, interval_days: clamped },
        { timeout: 15000, headers: { 'Content-Type': 'application/json' } }
      );
      const data = resp.data || {};
      const savedBackendTz = data.timezone || backendTz;
      const savedBackendTime = data.scheduled_time || backendTime;
      setScheduleBackendTimezone(savedBackendTz);
      setScheduleBackendTime(savedBackendTime);
      setScheduleTime(
        convertHhmmBetweenTimezones(savedBackendTime, savedBackendTz, scheduleTimezone)
      );
      if (data.interval_days != null) {
        setPipelineRequest((prev) => ({
          ...prev,
          frequency: clampFrequencyDays(data.interval_days),
        }));
      }
      setScheduleNextRunTime(data.next_run_time || null);
      setScheduleCheckpoint(data.checkpoint || null);
      setScheduleNextWindow(data.next_window || null);
      setAutoRunEnabled(data.armed === true || data.enabled === true);
      setScheduleLocked(true);
      setFrequencyLocked(true);

      // Persist VALID_VALUES_FREQUENCY so the dashboard Frequency stays the source of truth
      // for other backend paths that still read the env/config var.
      const persistedValue = String(clamped);
      const currentValue = String(variables.VALID_VALUES_FREQUENCY ?? '').trim();
      if (currentValue !== persistedValue) {
        autoSaveConfigUpdates(
          { VALID_VALUES_FREQUENCY: persistedValue },
          `Schedule saved: ${scheduleTime} ${formatTimezoneLabel(scheduleTimezone)} every ${clamped} days`
        );
      } else {
        setMessage({
          type: 'success',
          text:
            data.message ||
            `Schedule saved: ${scheduleTime} ${formatTimezoneLabel(scheduleTimezone)} every ${clamped} days`,
        });
        setTimeout(() => setMessage({ type: '', text: '' }), 3000);
      }
    } catch (e) {
      const errorMsg = e.response
        ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}`
        : e.code === 'ECONNABORTED'
        ? 'Request timeout. Please try again.'
        : `Network error: ${e.message}. Make sure the API server is running.`;
      setMessage({ type: 'error', text: `Failed to save schedule: ${errorMsg}` });
      console.error('applyMasterSchedule error:', e);
    } finally {
      setScheduleSaving(false);
    }
  };

  const disableMasterSchedule = async () => {
    try {
      setScheduleSaving(true);
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.post(`${apiUrl}/api/pipelines/master/schedule/disable`, {}, { timeout: 15000 });
      const data = resp.data || {};
      setAutoRunEnabled(false);
      setScheduleNextRunTime(data.next_run_time || null);
      setScheduleCheckpoint(data.checkpoint || null);
      setScheduleNextWindow(data.next_window || null);
      setMessage({ type: 'info', text: data.message || 'Automatic runs disabled.' });
      setTimeout(() => setMessage({ type: '', text: '' }), 2500);
    } catch (e) {
      const detail = e?.response?.data?.detail;
      setMessage({
        type: 'error',
        text: `Failed to disable auto-run: ${detail || e.message}`,
      });
      // Still flip local UI so the operator can continue; backend may already be off.
      setAutoRunEnabled(false);
    } finally {
      setScheduleSaving(false);
    }
  };

  const loadDistricts = async () => {
    setDistrictsLoading(true);
    try {
      const response = await axios.get(`${API_BASE_URL}/api/districts`);
      setDistricts(response.data.districts || []);
    } catch (error) {
      console.error('Failed to load districts:', error);
      setMessage({ type: 'error', text: 'Failed to load districts from shapefile' });
    } finally {
      setDistrictsLoading(false);
    }
  };

  // Set up scroll handler after data loads
  useEffect(() => {
    if (Object.keys(editing).length === 0) return;

    const handleScroll = () => {
      const backToTopBtn = document.querySelector('.back-to-top');
      if (backToTopBtn) {
        if (window.pageYOffset > 300) backToTopBtn.classList.add('visible');
        else backToTopBtn.classList.remove('visible');
      }

      const allKeys = Object.keys(editing).sort();
      const categorized = {};
      Object.keys(groupedVariables).forEach((category) => {
        categorized[category] = allKeys.filter((key) => groupedVariables[category].includes(key));
      });
      const categorizedKeys = Object.values(categorized).flat();
      categorized.Other = allKeys.filter((key) => !categorizedKeys.includes(key));

      const groups = [
        'Storage & Cleanup',
        'Master Pipeline',
        'Training Samples',
        ...Object.keys(categorized).filter((cat) => categorized[cat].length > 0),
      ];
      const scrollPosition = window.pageYOffset + 150;
      for (let i = groups.length - 1; i >= 0; i--) {
        const element = document.getElementById(getGroupId(groups[i]));
        if (element && element.offsetTop <= scrollPosition) {
          setActiveGroup(groups[i]);
          break;
        }
      }
    };

    window.addEventListener('scroll', handleScroll);
    return () => window.removeEventListener('scroll', handleScroll);
  }, [editing]);

  const loadConfig = async () => {
    try {
      setLoading(true);
      setMessage({ type: '', text: '' });
      const apiUrl = API_BASE_URL || '';
      const response = await axios.get(`${apiUrl}/api/config`, {
        timeout: 10000,
        headers: { 'Content-Type': 'application/json' },
      });
      setVariables(response.data.variables || {});
      setEditing(filterHiddenVars(response.data.variables || {}));
    } catch (error) {
      const errorMsg = error.response
        ? `Server error: ${error.response.status} - ${error.response.data?.detail || error.message}`
        : error.code === 'ECONNABORTED'
        ? 'Request timeout. Is the API server running?'
        : `Network error: ${error.message}. Make sure the API server is running on port 8000.`;
      setMessage({ type: 'error', text: `Failed to load configuration: ${errorMsg}` });
      console.error('Config load error:', error);
    } finally {
      setLoading(false);
    }
  };

  const loadSchema = async () => {
    try {
      const apiUrl = API_BASE_URL || '';
      const response = await axios.get(`${apiUrl}/api/config/schema`, {
        timeout: 10000,
        headers: { 'Content-Type': 'application/json' },
      });
      setSchema(response.data.variables || {});
    } catch (error) {
      console.error('Failed to load schema:', error);
    }
  };

  const handleChange = (key, value) => {
    setEditing((prev) => ({ ...prev, [key]: value }));
  };

  const autoSaveConfigUpdates = async (updates, reason = 'Configuration updated') => {
    if (aoiAutoSaveTimerRef.current) clearTimeout(aoiAutoSaveTimerRef.current);
    aoiAutoSaveTimerRef.current = setTimeout(async () => {
      try {
        const apiUrl = API_BASE_URL || '';
        const resp = await axios.post(`${apiUrl}/api/config`, updates, {
          timeout: 10000,
          headers: { 'Content-Type': 'application/json' },
        });
        setVariables(resp.data.variables || variables);
        setEditing(filterHiddenVars(resp.data.variables || editing));
        setMessage({ type: 'success', text: resp.data.message || reason });
        setTimeout(() => setMessage({ type: '', text: '' }), 2000);
      } catch (error) {
        const errorMsg = error.response
          ? `Server error: ${error.response.status} - ${error.response.data?.detail || error.message}`
          : error.code === 'ECONNABORTED'
          ? 'Request timeout. Please try again.'
          : `Network error: ${error.message}. Make sure the API server is running.`;
        setMessage({ type: 'error', text: `Auto-save failed: ${errorMsg}` });
        console.error('Auto-save error:', error);
      }
    }, 400);
  };

  const handleSave = async () => {
    try {
      setSaving(true);
      setMessage({ type: '', text: '' });
      const apiUrl = API_BASE_URL || '';
      // Mark keys removed in the editor as null so API deletes them from DB + .env
      const payload = { ...editing };
      Object.keys(variables || {}).forEach((key) => {
        if (isHiddenKey(key)) return;
        if (!Object.prototype.hasOwnProperty.call(editing, key)) {
          payload[key] = null;
        }
      });
      const response = await axios.post(`${apiUrl}/api/config`, payload, {
        timeout: 15000,
        headers: { 'Content-Type': 'application/json' },
      });
      setVariables(response.data.variables || {});
      setEditing(filterHiddenVars(response.data.variables || {}));
      setMessage({
        type: 'success',
        text: response.data.message || 'Configuration saved to database and .env',
      });
      setTimeout(() => setMessage({ type: '', text: '' }), 3000);
    } catch (error) {
      const errorMsg = error.response
        ? `Server error: ${error.response.status} - ${error.response.data?.detail || error.message}`
        : error.code === 'ECONNABORTED'
        ? 'Request timeout. Please try again.'
        : `Network error: ${error.message}. Make sure the API server is running.`;
      setMessage({ type: 'error', text: `Failed to save configuration: ${errorMsg}` });
      console.error('Save error:', error);
    } finally {
      setSaving(false);
    }
  };

  const handleReset = () => {
    // Reset editor to last loaded values (keep runtime-managed keys hidden).
    setEditing(filterHiddenVars(variables));
    setMessage({ type: '', text: '' });
  };


  const handleDelete = (key) => {
    if (window.confirm(`Are you sure you want to delete ${key}?`)) {
      const newEditing = { ...editing };
      delete newEditing[key];
      setEditing(newEditing);
    }
  };

  const getVariableInfo = (key) =>
    schema[key] || { description: '', type: 'string', default: '', required: false, sensitive: false };

  const scrollToGroup = (category) => {
    const element = document.getElementById(`group-${category.replace(/\s+/g, '-').toLowerCase()}`);
    if (element) {
      const headerOffset = 100;
      const elementPosition = element.getBoundingClientRect().top;
      const offsetPosition = elementPosition + window.pageYOffset - headerOffset;
      window.scrollTo({ top: offsetPosition, behavior: 'smooth' });
      setActiveGroup(category);
      setShowMobileNav(false);
    }
  };

  const getGroupId = (category) => `group-${category.replace(/\s+/g, '-').toLowerCase()}`;

  const deleteInferenceOutputs = async () => {
    const baseDir = inferenceOutputs?.base_dir || '/app/data/results/inference';
    const itemCount = inferenceOutputs?.items?.length || 0;
    const confirmMessage = `Are you sure you want to delete all ${itemCount} items in:\n${baseDir}\n\nThis action cannot be undone.`;
    if (!window.confirm(confirmMessage)) return;

    try {
      setDeletingOutputs(true);
      setMessage({ type: '', text: '' });
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.delete(`${apiUrl}/api/results/inference`, { timeout: 30000 });
      setMessage({ type: 'success', text: resp.data?.message || 'Successfully deleted all inference outputs' });
      setInferenceOutputs({ exists: false, base_dir: baseDir, items: [] });
      setTimeout(() => setMessage({ type: '', text: '' }), 3000);
    } catch (e) {
      const errorMsg = e.response
        ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}`
        : e.code === 'ECONNABORTED'
        ? 'Request timeout. Please try again.'
        : `Network error: ${e.message}. Make sure the API server is running.`;
      setMessage({ type: 'error', text: `Failed to delete inference outputs: ${errorMsg}` });
      console.error('deleteInferenceOutputs error:', e);
    } finally {
      setDeletingOutputs(false);
    }
  };

  const cancelPipeline = async (pipelineId) => {
    try {
      setCancelingPipelineId(pipelineId);
      setMessage({ type: '', text: '' });
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.post(`${apiUrl}/api/pipelines/${pipelineId}/cancel`, null, { timeout: 15000 });
      setMessage({ type: 'success', text: resp.data?.message || `Cancelled pipeline ${pipelineId}` });
      setTimeout(() => setMessage({ type: '', text: '' }), 3000);
    } catch (e) {
      const errorMsg = e.response
        ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}`
        : e.code === 'ECONNABORTED'
        ? 'Request timeout. Please try again.'
        : `Network error: ${e.message}`;
      setMessage({ type: 'error', text: `Failed to cancel pipeline: ${errorMsg}` });
      console.error('cancelPipeline error:', e);
    } finally {
      setCancelingPipelineId(null);
    }
  };

  const loadInferenceOutputs = async ({ showToast = false } = {}) => {
    try {
      if (showToast) {
        window.scrollTo({ top: 0, behavior: 'smooth' });
        setMessage({ type: 'info', text: 'Refreshing outputs, pipeline status, and processing logs...' });
      }
      const apiUrl = API_BASE_URL || '';
      const [inferenceResp, phenologyResp] = await Promise.all([
        axios.get(`${apiUrl}/api/results/inference`, { timeout: 15000 }),
        axios.get(`${apiUrl}/api/results/phenology`, { timeout: 15000 }),
      ]);
      setInferenceOutputs(inferenceResp.data || { exists: false, base_dir: '', items: [] });
      setPhenologyOutputs(phenologyResp.data || { exists: false, base_dir: '', items: [] });

      // Refresh pipelines + job-id dropdowns
      try {
        const pipelinesResp = await axios.get(`${apiUrl}/api/pipelines`, { timeout: 15000, params: { limit: 50 } });
        const pipelines = Array.isArray(pipelinesResp.data) ? pipelinesResp.data : [];
        setRecentPipelines(pipelines);

        if (pipelineId) {
          try {
            const masterResp = await axios.get(`${apiUrl}/api/pipelines/${pipelineId}`, { timeout: 15000 });
            setPipeline(masterResp.data);
          } catch (e) {
            console.error('Failed to refresh master pipeline:', e);
          }
        }

        const step1Pipelines = pipelines.filter(
          (p) => p.pipeline_name === 'step1_sentinel_download' || (p.steps && Array.isArray(p.steps) && p.steps.some((s) => s.type === 'sentinel_download'))
        );
        const step2Pipelines = pipelines.filter(
          (p) => p.pipeline_name === 'step2_rs_preprocessing' || (p.steps && Array.isArray(p.steps) && p.steps.some((s) => s.type === 'rs_preprocessing'))
        );
        const step3Pipelines = pipelines.filter(
          (p) => p.pipeline_name === 'step3_rice_inference' || (p.steps && Array.isArray(p.steps) && p.steps.some((s) => s.type === 'rice_inference'))
        );
        const step4Pipelines = pipelines.filter(
          (p) => p.pipeline_name === 'step4_rice_phenology'
        );

        const completedStep1Pipelines = step1Pipelines
          .filter((p) => p.status?.toLowerCase() === 'completed')
          .sort((a, b) => new Date(b.created_at) - new Date(a.created_at));

        const step1JobIds = [];
        const pipelineDetailsPromises = completedStep1Pipelines.map(async (p) => {
          try {
            const fullPipelineResp = await axios.get(`${apiUrl}/api/pipelines/${p.id}`, { timeout: 10000 });
            return { pipeline: p, fullPipeline: fullPipelineResp.data || p };
          } catch (e) {
            console.error(`Failed to fetch full pipeline ${p.id}:`, e);
            return { pipeline: p, fullPipeline: p };
          }
        });

        const pipelineDetailsResults = await Promise.all(pipelineDetailsPromises);
        pipelineDetailsResults.forEach(({ pipeline: p, fullPipeline }) => {
          let aoi = null;
          let collection = null;
          let years = null;
          let months = null;

          if (fullPipeline.steps && Array.isArray(fullPipeline.steps)) {
            const sentinelStep = fullPipeline.steps.find((s) => s.type === 'sentinel_download' || s.name === 'sentinel_download');
            if (sentinelStep && sentinelStep.config) {
              const config = sentinelStep.config;
              aoi = config.aoi || config.AOI || null;
              collection = config.collection || config.COLLECTION || null;
              years = config.years || config.YEARS || null;
              months = config.months || config.MONTHS || null;
              if (Array.isArray(years)) years = years.join(', ');
              else if (years) years = String(years);
              months = formatMonths(months);
              if (Array.isArray(aoi)) aoi = aoi.join(', ');
              else if (aoi) aoi = String(aoi);
              if (Array.isArray(collection)) collection = collection.join(', ');
              else if (collection) collection = String(collection);
            }
          }

          const mainParts = [];
          if (aoi) mainParts.push(aoi);
          if (collection) mainParts.push(collection);
          const timeParts = [];
          if (years) timeParts.push(years);
          if (months) timeParts.push(months);
          let infoStr = '';
          if (mainParts.length > 0) infoStr = mainParts.join(', ');
          if (timeParts.length > 0) infoStr += (infoStr ? ' ' : '') + `(${timeParts.join(' - ')})`;
          infoStr = infoStr ? ` - ${infoStr}` : '';

          if (p.id && !step1JobIds.some((j) => j.value === `pipeline_${p.id}`)) {
            step1JobIds.push({ value: `pipeline_${p.id}`, label: `Pipeline ${p.id} - All jobs${infoStr}` });
          }
        });
        setAvailableStep1JobIds(step1JobIds);

        const completedStep2Pipelines = step2Pipelines
          .filter((p) => p.status?.toLowerCase() === 'completed')
          .sort((a, b) => new Date(b.created_at) - new Date(a.created_at));

        const step2JobIdInfoMap = new Map();
        const step2PipelineDetailsPromises = completedStep2Pipelines.map(async (p) => {
          try {
            const fullPipelineResp = await axios.get(`${apiUrl}/api/pipelines/${p.id}`, { timeout: 10000 });
            const fullPipeline = fullPipelineResp.data || p;

            let aoi = null;
            let collection = null;
            let years = null;
            let months = null;

            if (fullPipeline.steps && Array.isArray(fullPipeline.steps)) {
              const rsStep =
                fullPipeline.steps.find(
                  (s) => s.type === 'rs_preprocessing' || s.name === 'rs_preprocessing'
                ) || null;

              if (rsStep && rsStep.config) {
                const config = rsStep.config;
                aoi = config.aoi || config.AOI || null;
                collection = config.collection || config.COLLECTION || null;
                years = config.years || config.YEARS || null;
                months = config.months || config.MONTHS || null;

                if (Array.isArray(years)) years = years.join(', ');
                else if (years) years = String(years);
                months = formatMonths(months);

                if (Array.isArray(aoi)) aoi = aoi.join(', ');
                else if (aoi) aoi = String(aoi);
                if (Array.isArray(collection)) collection = collection.join(', ');
                else if (collection) collection = String(collection);
              }
            }

            const mainParts = [];
            if (aoi) mainParts.push(aoi);
            if (collection) mainParts.push(collection);
            const timeParts = [];
            if (years) timeParts.push(years);
            if (months) timeParts.push(months);

            let infoStr = '';
            if (mainParts.length > 0) infoStr = mainParts.join(', ');
            if (timeParts.length > 0) infoStr += (infoStr ? ' ' : '') + `(${timeParts.join(' - ')})`;
            infoStr = infoStr ? ` - ${infoStr}` : '';

            step2JobIdInfoMap.set(
              p.id,
              infoStr || ` (${new Date(p.created_at).toLocaleDateString()})`
            );
          } catch (e) {
            console.error(`Failed to fetch full pipeline for Step 2 job label ${p.id}:`, e);
            step2JobIdInfoMap.set(p.id, ` (${new Date(p.created_at).toLocaleDateString()})`);
          }
        });

        await Promise.all(step2PipelineDetailsPromises);

        const step2JobIds = [];
        completedStep2Pipelines.forEach((p) => {
          if (p.id && !step2JobIds.some((j) => j.value === `pipeline_${p.id}`)) {
            const infoSuffix = step2JobIdInfoMap.get(p.id) || '';
            step2JobIds.push({
              value: `pipeline_${p.id}`,
              label: `Pipeline ${p.id} - All jobs${infoSuffix}`,
            });
          }
        });
        setAvailableStep2JobIds(step2JobIds);

        const completedStep3Pipelines = step3Pipelines
          .filter((p) => p.status?.toLowerCase() === 'completed')
          .sort((a, b) => new Date(b.created_at) - new Date(a.created_at));

        const step3JobIds = [];
        completedStep3Pipelines.forEach((p) => {
          if (p.id && !step3JobIds.some((j) => j.value === `pipeline_${p.id}`)) {
            step3JobIds.push({
              value: `pipeline_${p.id}`,
              label: `Pipeline ${p.id} - All jobs (${new Date(p.created_at).toLocaleDateString()})`,
            });
          }
        });
        setAvailableStep3JobIds(step3JobIds);

        if (step1Pipelines.length > 0) {
          const latestStep1 = step1Pipelines.sort((a, b) => new Date(b.created_at) - new Date(a.created_at))[0];
          setStep1Pipeline(latestStep1);
        }
        if (step2Pipelines.length > 0) {
          const latestStep2 = step2Pipelines.sort((a, b) => new Date(b.created_at) - new Date(a.created_at))[0];
          setStep2Pipeline(latestStep2);
        }
        if (step3Pipelines.length > 0) {
          const latestStep3 = step3Pipelines.sort((a, b) => new Date(b.created_at) - new Date(a.created_at))[0];
          setStep3Pipeline(latestStep3);
        }
        if (step4Pipelines.length > 0) {
          const latestStep4 = step4Pipelines.sort((a, b) => new Date(b.created_at) - new Date(a.created_at))[0];
          setStep4Pipeline(latestStep4);
        }
      } catch (e) {
        console.error('Failed to refresh pipeline statuses:', e);
      }
      if (showToast) {
        setMessage({ type: 'success', text: 'Refresh completed: outputs, pipeline status, and processing logs updated.' });
        setTimeout(() => setMessage({ type: '', text: '' }), 2500);
      }
    } catch (e) {
      console.error('Failed to load inference outputs:', e);
      if (showToast) {
        const errorMsg = e.response
          ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}`
          : e.code === 'ECONNABORTED'
          ? 'Request timeout. Please try again.'
          : `Network error: ${e.message}. Make sure the API server is running.`;
        setMessage({ type: 'error', text: `Refresh failed: ${errorMsg}` });
      }
    }
  };

  const pollPipelineStatus = (pipelineId, setPipelineState, stepName) => {
    if (!pipelineId) return;
    const pollInterval = setInterval(async () => {
      try {
        const apiUrl = API_BASE_URL || '';
        const resp = await axios.get(`${apiUrl}/api/pipelines/${pipelineId}`, { timeout: 15000 });
        const status = resp.data?.status;
        setPipelineState(resp.data);
        if (status === 'completed') {
          clearInterval(pollInterval);
          setMessage({ type: 'success', text: `${stepName} completed successfully!` });
        } else if (status === 'failed') {
          clearInterval(pollInterval);
          setMessage({ type: 'error', text: `${stepName} failed: ${resp.data?.error_message || 'Unknown error'}` });
        }
      } catch (e) {
        console.error(`Error polling ${stepName} status:`, e);
      }
    }, 5000);
    setTimeout(() => clearInterval(pollInterval), 1800000);
  };

  const runStep1 = async () => {
    try {
      setStep1Loading(true);
      setMessage({ type: '', text: '' });

      const apiUrl = API_BASE_URL || '';
      const defaultBounds = [
        [114.431628, -8.061622],
        [115.712436, -8.849259],
      ];

      const selectedAoi = Array.isArray(pipelineRequest.aoi) ? pipelineRequest.aoi.filter(Boolean) : [];
      let bounds = defaultBounds;
      if (selectedAoi.length > 0) {
        try {
          const districtsParam = encodeURIComponent(selectedAoi.join(','));
          const bboxResp = await axios.get(`${apiUrl}/api/districts?districts=${districtsParam}`, { timeout: 20000 });
          const bbox = bboxResp?.data?.bbox;
          if (Array.isArray(bbox) && bbox.length === 2 && Array.isArray(bbox[0]) && Array.isArray(bbox[1])) {
            bounds = bbox;
          }
        } catch (e) {
          // Fallback to Bali bbox if bbox lookup fails
          bounds = defaultBounds;
        }
      }

      const collections = Array.isArray(pipelineRequest.collection)
        ? pipelineRequest.collection.length > 0
          ? pipelineRequest.collection
          : ['s1']
        : [pipelineRequest.collection || 's1'];

      const baseDir = variables.BALI_BASE_DIR || variables.DATA_BASE_DIR || '/app/data';
      const sentinelWorkdir =
        variables.WORKDIR_SENTINEL ||
        `${baseDir.replace(/\/$/, '')}/intermediary/sentinel_downloads`;

      const years = resolveSelectedYears();
      const months = Array.isArray(pipelineRequest.months) && pipelineRequest.months.length ? pipelineRequest.months : Array.from({ length: 12 }, (_, i) => i + 1);
      const derivedTimeBounds = deriveTimeBoundsFromSelections(years, months);

      const body = {
        name: 'step1_sentinel_download',
        cleanup_raw: false,
        cleanup_after_publish: false,
        steps: [
          {
            name: 'sentinel_download',
            type: 'sentinel_download',
            config: {
              aoi: pipelineRequest.aoi && pipelineRequest.aoi.length > 0 ? pipelineRequest.aoi : null,
              workdir: sentinelWorkdir,
              bounds: bounds,
              years: years,
              months: months,
              collection: collections.length === 1 ? collections[0] : collections,
              frequency: clampFrequencyDays(pipelineRequest.frequency),
              index: pipelineRequest.index || 'NDVI',
              sensor: pipelineRequest.sensor || 'sentinel30',
              search_method: 'intersect',
              overlap: 10.0,
              option: pipelineRequest.sentinel_option || 'fetch',
              time_bounds: pipelineRequest.time_bounds || derivedTimeBounds,
            },
          },
        ],
      };

      const resp = await axios.post(`${apiUrl}/api/pipelines`, body, { timeout: 60000 });
      setStep1Pipeline(resp.data);
      setMessage({ type: 'success', text: `Step 1 (Download) started (Pipeline ID: ${resp.data?.id})` });
      pollPipelineStatus(resp.data?.id, setStep1Pipeline, `Step 1 (Download)`);
    } catch (e) {
      const errorMsg = e.response ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}` : e.message;
      setMessage({ type: 'error', text: `Failed to start Step 1: ${errorMsg}` });
      console.error('runStep1 error:', e);
    } finally {
      setStep1Loading(false);
    }
  };

  const runStep2 = async () => {
    try {
      setStep2Loading(true);
      setMessage({ type: '', text: '' });
      if (availableStep1JobIds.length > 0 && !selectedStep1JobId) {
        setMessage({ type: 'error', text: 'Please select a Step 1 job ID to proceed' });
        setStep2Loading(false);
        return;
      }
      const pipelineIdRef =
        (selectedStep1JobId && String(selectedStep1JobId).startsWith('pipeline_') ? selectedStep1JobId.replace('pipeline_', '') : null) ||
        step1Pipeline?.id ||
        null;
      const apiUrl = API_BASE_URL || '';
      const years = resolveSelectedYears();
      const rs_year = years[0];
      const collections = Array.isArray(pipelineRequest.collection)
        ? pipelineRequest.collection.length > 0
          ? pipelineRequest.collection
          : ['s1']
        : [pipelineRequest.collection || 's1'];
      const months = Array.isArray(pipelineRequest.months) && pipelineRequest.months.length ? pipelineRequest.months : Array.from({ length: 12 }, (_, i) => i + 1);

      const body = {
        name: 'step2_rs_preprocessing',
        pipeline_id: pipelineIdRef ? Number(pipelineIdRef) : null,
        cleanup_raw: false,
        cleanup_after_publish: false,
        steps: [
          {
            name: 'rs_preprocessing',
            type: 'rs_preprocessing',
            config: {
              aoi: pipelineRequest.aoi && pipelineRequest.aoi.length > 0 ? pipelineRequest.aoi : null,
              collection: collections.length === 1 ? collections[0] : collections,
              years: years,
              months: months,
              workdir: `${String(variables.BALI_BASE_DIR || variables.DATA_BASE_DIR || '/app/data').replace(/\/$/, '')}/intermediary`,
              year: rs_year,
              sensor: pipelineRequest.sensor || 'sentinel30',
              frequency: clampFrequencyDays(pipelineRequest.frequency),
              overlap: false,
              index: pipelineRequest.index || 'NDVI',
              hls_preprocessing_enabled: pipelineRequest.hls_preprocessing_enabled !== false,
              s2_l2a_ndvi_enabled: !!pipelineRequest.s2_l2a_ndvi_enabled,
              steps: ['mosaic', 'indices', 'merge', 'count_valid', 's1_extraction', 'feature_parquet'],
              skip_if_exists: true,
              outdir: 'mosaic_imageries',
              ...(selectedStep1JobId && (
                String(selectedStep1JobId).startsWith('pipeline_')
                  ? { step1_pipeline_id: Number(String(selectedStep1JobId).replace('pipeline_', '')) }
                  : { step1_job_id: Number(selectedStep1JobId) }
              )),
            },
          },
        ],
      };

      const resp = await axios.post(`${apiUrl}/api/pipelines`, body, { timeout: 60000 });
      setStep2Pipeline(resp.data);
      setMessage({ type: 'success', text: `Step 2 (RS Preprocessing) started (Pipeline ID: ${resp.data?.id})` });
      pollPipelineStatus(resp.data?.id, setStep2Pipeline, 'Step 2 (RS Preprocessing)');
    } catch (e) {
      const errorMsg = e.response ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}` : e.message;
      setMessage({ type: 'error', text: `Failed to start Step 2: ${errorMsg}` });
      console.error('runStep2 error:', e);
    } finally {
      setStep2Loading(false);
    }
  };

  const runStep3 = async () => {
    try {
      setStep3Loading(true);
      setMessage({ type: '', text: '' });
      if (availableStep2JobIds.length > 0 && !selectedStep2JobId) {
        setMessage({ type: 'error', text: 'Please select a Step 2 job ID to proceed' });
        setStep3Loading(false);
        return;
      }
      const pipelineIdRef =
        (selectedStep1JobId && String(selectedStep1JobId).startsWith('pipeline_') ? selectedStep1JobId.replace('pipeline_', '') : null) ||
        (selectedStep2JobId && String(selectedStep2JobId).startsWith('pipeline_') ? selectedStep2JobId.replace('pipeline_', '') : null) ||
        step1Pipeline?.id ||
        null;
      const apiUrl = API_BASE_URL || '';
      const aoi = pipelineRequest.aoi && pipelineRequest.aoi.length > 0 ? (Array.isArray(pipelineRequest.aoi) ? pipelineRequest.aoi[0] : pipelineRequest.aoi) : 'Tabanan';
      const tsMaxWorkers = Number(pipelineRequest.ts_max_workers || 0);
      const inferMaxWorkers = Number(pipelineRequest.infer_max_workers || 0);
      const inferSliceCpuThreads = Number(pipelineRequest.infer_slice_cpu_threads || 0);
      const inferModelNJobs = Number(pipelineRequest.infer_model_n_jobs || 0);
      const forceOpticalPrep = parseBoolConfig(
        editing.FORCE_OPTICAL_PREP ?? variables.FORCE_OPTICAL_PREP,
        false
      );
      const includeLswiCog = parseBoolConfig(
        editing.INCLUDE_VALID_VALUES_LSWI_COG ?? variables.INCLUDE_VALID_VALUES_LSWI_COG,
        true
      );

      const years = resolveSelectedYears();
      const s1DataYear = years && years.length > 0 ? Math.max(...years) : undefined;
      const configuredInferenceModelPath = String(
        editing.XGB_MODEL_PATH ?? variables.XGB_MODEL_PATH ?? ''
      ).trim();
      const pinnedInferenceModelPath = configuredInferenceModelPath;
      const rawDataYear = editing.DATA_YEAR ?? variables.DATA_YEAR;
      const dataYearParsed =
        rawDataYear !== undefined && rawDataYear !== null && String(rawDataYear).trim() !== ''
          ? parseInt(String(rawDataYear).trim(), 10)
          : NaN;
      const featureYearFields = Number.isFinite(dataYearParsed)
        ? { data_year: dataYearParsed, feature_data_year: dataYearParsed }
        : {};

      const inference_steps = [
        { name: 'reproject_s1', type: 'reproject_s1', config: { aoi: aoi } },
        { name: 'extract_vv_vh', type: 'extract_vv_vh', config: { aoi: aoi } },
        { name: 'prepare_pairs', type: 'prepare_pairs', config: { aoi: aoi, skip_if_exists: true } },
        { name: 'run_pairs', type: 'run_pairs', config: { aoi: aoi, skip_if_exists: true } },
        { name: 'build_id_slices', type: 'build_id_slices', config: { aoi: aoi, num_slices: 90, skip_if_exists: true } },
        { name: 'run_timeseries_array', type: 'run_timeseries_array', config: { aoi: aoi, num_slices: 90, ...(tsMaxWorkers > 0 ? { max_workers: tsMaxWorkers } : {}) } },
        {
          name: 'run_inference_array',
          type: 'run_inference_array',
          config: {
            aoi: aoi,
            num_slices: 90,
            auto_train_if_missing: true,
            ...(pinnedInferenceModelPath ? { xgb_model_path: pinnedInferenceModelPath } : {}),
            ...(inferMaxWorkers > 0 ? { max_workers: inferMaxWorkers } : {}),
            ...(inferSliceCpuThreads > 0 ? { slice_cpu_threads: inferSliceCpuThreads } : {}),
            ...(inferModelNJobs > 0 ? { model_n_jobs: inferModelNJobs } : {}),
          },
        },
        { name: 'merge_inference_to_tif', type: 'merge_inference_to_tif', config: { aoi: aoi, variant_tag: 'xgb' } },
      ];

      const body = {
        name: 'step3_rice_inference',
        pipeline_id: pipelineIdRef ? Number(pipelineIdRef) : null,
        cleanup_raw: false,
        cleanup_after_publish: false,
        steps: [
          {
            name: 'rice_inference',
            type: 'rice_inference',
            config: {
              steps: inference_steps,
              force_optical_prep: forceOpticalPrep,
              include_valid_values_lswi_cog: includeLswiCog,
              use_keyed_model: false,
              ...(pinnedInferenceModelPath ? { xgb_model_path: pinnedInferenceModelPath } : {}),
              ...(pinnedInferenceModelPath ? { pinned_xgb_model_path: pinnedInferenceModelPath } : {}),
              env: {},
              ...(s1DataYear !== undefined ? { s1_data_year: s1DataYear } : {}),
              ...featureYearFields,
              ...(selectedStep2JobId && {
                step2_job_id: String(selectedStep2JobId).startsWith('pipeline_') ? selectedStep2JobId.replace('pipeline_', '') : selectedStep2JobId,
              }),
            },
          },
        ],
      };

      const resp = await axios.post(`${apiUrl}/api/pipelines`, body, { timeout: 60000 });
      setStep3Pipeline(resp.data);
      setMessage({ type: 'success', text: `Step 3 (Rice Inference) started (Pipeline ID: ${resp.data?.id})` });
      pollPipelineStatus(resp.data?.id, setStep3Pipeline, 'Step 3 (Rice Inference)');
    } catch (e) {
      const errorMsg = e.response ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}` : e.message;
      setMessage({ type: 'error', text: `Failed to start Step 3: ${errorMsg}` });
      console.error('runStep3 error:', e);
    } finally {
      setStep3Loading(false);
    }
  };

  const runStep4 = async () => {
    try {
      setStep4Loading(true);
      setMessage({ type: '', text: '' });
      const apiUrl = API_BASE_URL || '';
      const selectedAoi = pipelineRequest.aoi && pipelineRequest.aoi.length > 0
        ? (Array.isArray(pipelineRequest.aoi) ? pipelineRequest.aoi[0] : pipelineRequest.aoi)
        : 'Tabanan';
      const aoiSlug = slugifyAoiNames(selectedAoi || 'Tabanan');
      const baseDir = String(variables.BALI_BASE_DIR || variables.DATA_BASE_DIR || '/app/data').replace(/\/$/, '');
      const defaultStep3Extent = `${baseDir}/results/inference/${aoiSlug}_class_xgb.tif`;
      const step3RiceExtentTif = String(
        pipelineRequest.phenology_step3_rice_extent_tif || defaultStep3Extent
      ).trim();
      const thresholds = {
        ...DEFAULT_PHENOLOGY_THRESHOLDS,
        ...(pipelineRequest.phenology_thresholds || {}),
      };
      const toNum = (value, fallback) => {
        const num = Number(value);
        return Number.isFinite(num) ? num : fallback;
      };
      const normalizedThresholds = {
        flooded_ndvi_last_max: toNum(thresholds.flooded_ndvi_last_max, DEFAULT_PHENOLOGY_THRESHOLDS.flooded_ndvi_last_max),
        flooded_lswi_last_min: toNum(thresholds.flooded_lswi_last_min, DEFAULT_PHENOLOGY_THRESHOLDS.flooded_lswi_last_min),
        flooded_vh_last_max: toNum(thresholds.flooded_vh_last_max, DEFAULT_PHENOLOGY_THRESHOLDS.flooded_vh_last_max),
        vegetative_ndvi_last_min: toNum(thresholds.vegetative_ndvi_last_min, DEFAULT_PHENOLOGY_THRESHOLDS.vegetative_ndvi_last_min),
        vegetative_ndvi_last_max: toNum(thresholds.vegetative_ndvi_last_max, DEFAULT_PHENOLOGY_THRESHOLDS.vegetative_ndvi_last_max),
        vegetative_ndvi_amp_min: toNum(thresholds.vegetative_ndvi_amp_min, DEFAULT_PHENOLOGY_THRESHOLDS.vegetative_ndvi_amp_min),
        vegetative_vh_amp_min: toNum(thresholds.vegetative_vh_amp_min, DEFAULT_PHENOLOGY_THRESHOLDS.vegetative_vh_amp_min),
        generative_ndvi_max_min: toNum(thresholds.generative_ndvi_max_min, DEFAULT_PHENOLOGY_THRESHOLDS.generative_ndvi_max_min),
        generative_ndvi_last_min: toNum(thresholds.generative_ndvi_last_min, DEFAULT_PHENOLOGY_THRESHOLDS.generative_ndvi_last_min),
        generative_lswi_mean_min: toNum(thresholds.generative_lswi_mean_min, DEFAULT_PHENOLOGY_THRESHOLDS.generative_lswi_mean_min),
        generative_vh_last_min: toNum(thresholds.generative_vh_last_min, DEFAULT_PHENOLOGY_THRESHOLDS.generative_vh_last_min),
        harvest_ndvi_max_min: toNum(thresholds.harvest_ndvi_max_min, DEFAULT_PHENOLOGY_THRESHOLDS.harvest_ndvi_max_min),
        harvest_ndvi_last_max: toNum(thresholds.harvest_ndvi_last_max, DEFAULT_PHENOLOGY_THRESHOLDS.harvest_ndvi_last_max),
        harvest_ndvi_amp_min: toNum(thresholds.harvest_ndvi_amp_min, DEFAULT_PHENOLOGY_THRESHOLDS.harvest_ndvi_amp_min),
        harvest_vvvh_last_min: toNum(thresholds.harvest_vvvh_last_min, DEFAULT_PHENOLOGY_THRESHOLDS.harvest_vvvh_last_min),
        harvest_vvvh_amp_min: toNum(thresholds.harvest_vvvh_amp_min, DEFAULT_PHENOLOGY_THRESHOLDS.harvest_vvvh_amp_min),
        harvest_vh_drop_min: toNum(thresholds.harvest_vh_drop_min, DEFAULT_PHENOLOGY_THRESHOLDS.harvest_vh_drop_min),
        fallow_ndvi_last_max: toNum(thresholds.fallow_ndvi_last_max, DEFAULT_PHENOLOGY_THRESHOLDS.fallow_ndvi_last_max),
        fallow_lswi_last_max: toNum(thresholds.fallow_lswi_last_max, DEFAULT_PHENOLOGY_THRESHOLDS.fallow_lswi_last_max),
        fallow_vh_last_max: toNum(thresholds.fallow_vh_last_max, DEFAULT_PHENOLOGY_THRESHOLDS.fallow_vh_last_max),
        fallow_vvvh_last_max: toNum(thresholds.fallow_vvvh_last_max, DEFAULT_PHENOLOGY_THRESHOLDS.fallow_vvvh_last_max),
      };
      const pipelineIdRef =
        (selectedStep3JobId && String(selectedStep3JobId).startsWith('pipeline_') ? selectedStep3JobId.replace('pipeline_', '') : null) ||
        (selectedStep2JobId && String(selectedStep2JobId).startsWith('pipeline_') ? selectedStep2JobId.replace('pipeline_', '') : null) ||
        step3Pipeline?.id ||
        null;
      const phenologyYears = resolveSelectedYears();
      const phenologyDataYear = Number(phenologyYears[phenologyYears.length - 1] || variables.DATA_YEAR || new Date().getFullYear());
      const hlsMergeFrequency = clampFrequencyDays(
        pipelineRequest.frequency ?? variables.VALID_VALUES_FREQUENCY ?? DEFAULT_FREQUENCY_DAYS
      );
      const hlsMergedDir = resolveHlsMergedDir({
        baseDir,
        variables,
        frequencyDays: hlsMergeFrequency,
        dataYear: phenologyDataYear,
      });
      const ndviCogPath = resolveValidValuesNdviCog({
        baseDir,
        variables,
        dataYear: phenologyDataYear,
      });
      const s2ScenesDir = resolveS2ScenesDir({
        baseDir,
        aoiSlug: selectedAoi,
        dataYear: phenologyDataYear,
        variables,
      });
      const opticalSource = resolveOpticalSource({
        s2Enabled: !!pipelineRequest.s2_l2a_ndvi_enabled,
        hlsEnabled: pipelineRequest.hls_preprocessing_enabled !== false,
      });

      const body = {
        name: 'step4_rice_phenology',
        pipeline_id: pipelineIdRef ? Number(pipelineIdRef) : null,
        cleanup_raw: false,
        cleanup_after_publish: false,
        steps: [
          {
            name: 'rice_inference',
            type: 'rice_inference',
            config: {
              aoi: selectedAoi,
              steps: [
                {
                  name: 'phenology_classification',
                  type: 'phenology_classification',
                  config: {
                    aoi: selectedAoi,
                    step3_rice_extent_tif: step3RiceExtentTif,
                    composite_days: Number(pipelineRequest.phenology_composite_days || 30),
                    composite_agg: String(pipelineRequest.phenology_composite_agg || 'median'),
                    thresholds: normalizedThresholds,
                    data_year: phenologyDataYear,
                    rs_year: phenologyDataYear,
                    frequency: hlsMergeFrequency,
                    hls_merge_frequency: hlsMergeFrequency,
                    hls_merged_dir: hlsMergedDir,
                    ndvi_cog_path: ndviCogPath,
                    optical_source: opticalSource,
                    s2_scenes_dir: s2ScenesDir,
                  },
                },
              ],
              ...(selectedStep3JobId && {
                step3_job_id: String(selectedStep3JobId).startsWith('pipeline_') ? selectedStep3JobId.replace('pipeline_', '') : selectedStep3JobId,
              }),
            },
          },
        ],
      };

      const resp = await axios.post(`${apiUrl}/api/pipelines`, body, { timeout: 60000 });
      setStep4Pipeline(resp.data);
      setMessage({ type: 'success', text: `Step 4 (Phenology Classification) started (Pipeline ID: ${resp.data?.id})` });
      pollPipelineStatus(resp.data?.id, setStep4Pipeline, 'Step 4 (Phenology Classification)');
    } catch (e) {
      const errorMsg = e.response ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}` : e.message;
      setMessage({ type: 'error', text: `Failed to start Step 4: ${errorMsg}` });
      console.error('runStep4 error:', e);
    } finally {
      setStep4Loading(false);
    }
  };

  const _bestEffortCleanupContext = () => {
    const step1Job =
      (selectedStep1JobId && !String(selectedStep1JobId).startsWith('pipeline_') ? Number(selectedStep1JobId) : null) ||
      step1Pipeline?.results?.sentinel_download?.job_id ||
      null;
    const step2Job =
      (selectedStep2JobId && !String(selectedStep2JobId).startsWith('pipeline_') ? Number(selectedStep2JobId) : null) ||
      step2Pipeline?.results?.rs_preprocessing?.job_id ||
      null;
    const step3Job =
      (selectedStep3JobId && !String(selectedStep3JobId).startsWith('pipeline_') ? Number(selectedStep3JobId) : null) ||
      step3Pipeline?.results?.rice_inference?.job_id ||
      null;
    const ctx = {};
    if (step1Job) ctx.step1_job_id = step1Job;
    if (step2Job) ctx.step2_job_id = step2Job;
    if (step3Job) ctx.step3_job_id = step3Job;
    return ctx;
  };

  const publishToGeoServer = async ({ selectedDatasetPath = null, datasetSource = 'inference' } = {}) => {
    try {
      setGeoserverPublishing(true);
      setMessage({ type: '', text: '' });
      if (datasetSource === 'inference' && availableStep3JobIds.length > 0 && !selectedStep3JobId) {
        setMessage({ type: 'error', text: 'Please select a Step 3 pipeline ID to proceed' });
        setGeoserverPublishing(false);
        return;
      }
      const pipelineIdRef =
        (selectedStep1JobId && String(selectedStep1JobId).startsWith('pipeline_') ? selectedStep1JobId.replace('pipeline_', '') : null) ||
        (selectedStep3JobId && String(selectedStep3JobId).startsWith('pipeline_') ? selectedStep3JobId.replace('pipeline_', '') : null) ||
        step1Pipeline?.id ||
        null;
      const apiUrl = API_BASE_URL || '';

      const sourceIsPhenology = String(datasetSource || 'inference').toLowerCase() === 'phenology';
      const body = {
        name: sourceIsPhenology ? 'publish_phenology_to_geoserver' : 'publish_to_geoserver',
        pipeline_id: pipelineIdRef ? Number(pipelineIdRef) : null,
        cleanup_raw: pipelineRequest.cleanup_raw !== false,
        cleanup_after_publish: pipelineRequest.cleanup_raw === true,
        cleanup_context: _bestEffortCleanupContext(),
        steps: [
          {
            name: 'geoserver_publish',
            type: 'geoserver_publish',
            config: {
              input_dir: sourceIsPhenology ? 'results/phenology' : 'results/inference',
              output_format: sourceIsPhenology ? 'vector' : 'postgis',
              output_dir: sourceIsPhenology ? 'results/phenology/vectors' : 'results/inference/vectors',
              class_value: 1,
              pattern: selectedDatasetPath || (sourceIsPhenology ? '*.tif' : '*_class_xgb.tif'),
              postgis_upsert: true,
              cleanup_raw: pipelineRequest.cleanup_raw !== false,
              cleanup_context: _bestEffortCleanupContext(),
              collection: Array.isArray(pipelineRequest.collection)
                ? pipelineRequest.collection.join(',')
                : pipelineRequest.collection || null,
              years: pipelineRequest.years || null,
              months: Array.isArray(pipelineRequest.months) ? pipelineRequest.months.join(',') : null,
              geoserver_postgis_publish: true,
              geoserver_store_name: sourceIsPhenology ? 'rice_phenology' : 'inference_store',
              geoserver_schema: 'public',
              geoserver_style_profile: sourceIsPhenology ? 'phenology_stages' : null,
              ...(datasetSource === 'inference' && selectedStep3JobId && {
                step3_job_id: String(selectedStep3JobId).startsWith('pipeline_') ? selectedStep3JobId.replace('pipeline_', '') : selectedStep3JobId,
              }),
            },
          },
        ],
      };

      const resp = await axios.post(`${apiUrl}/api/pipelines`, body, { timeout: 60000 });
      setMessage({
        type: 'success',
        text: `GeoServer publishing started for ${sourceIsPhenology ? 'phenology' : 'inference'} dataset (Pipeline ID: ${resp.data?.id}).`,
      });
    } catch (e) {
      const errorMsg = e.response ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}` : e.message;
      setMessage({ type: 'error', text: `Failed to publish to GeoServer: ${errorMsg}` });
      console.error('publishToGeoServer error:', e);
    } finally {
      setGeoserverPublishing(false);
    }
  };

  const fetchJobLogs = async (jobId) => {
    try {
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.get(`${apiUrl}/api/jobs/${jobId}/logs`, { timeout: 15000, params: { limit: 500 } });
      const logs = Array.isArray(resp.data) ? resp.data : [];
      const formatted = logs.slice().reverse().map((entry) => formatLogEntry(entry, displayTimezone));
      setPipelineLogs((prev) => ({ ...prev, [jobId]: formatted }));
    } catch (e) {
      console.error(`Failed to load logs for job ${jobId}:`, e);
    }
  };

  const startMasterPipeline = async () => {
    try {
      setPipelineLoading(true);
      setMessage({ type: '', text: '' });
      const apiUrl = API_BASE_URL || '';
      const indexValue = Array.isArray(pipelineRequest.index)
        ? (pipelineRequest.index.find((v) => String(v).trim()) || 'NDVI')
        : (pipelineRequest.index || 'NDVI');
      const masterYears = resolveSelectedYears();
      const body = {
        include_training: pipelineRequest.include_training !== false,
        schedule_from_this_run: pipelineRequest.schedule_from_this_run !== false,
        aoi: pipelineRequest.aoi && pipelineRequest.aoi.length > 0 ? pipelineRequest.aoi : null,
        years: masterYears,
        months: Array.isArray(pipelineRequest.months) && pipelineRequest.months.length ? pipelineRequest.months : null,
        sentinel_option: pipelineRequest.sentinel_option || 'fetch',
        sensor: pipelineRequest.sensor || 'sentinel30',
        frequency: clampFrequencyDays(pipelineRequest.frequency),
        index: String(indexValue),
        collection: Array.isArray(pipelineRequest.collection) ? (pipelineRequest.collection.length > 0 ? pipelineRequest.collection : ['s1']) : [pipelineRequest.collection || 's1'],
        hls_preprocessing_enabled: pipelineRequest.hls_preprocessing_enabled !== false,
        s2_l2a_ndvi_enabled: !!pipelineRequest.s2_l2a_ndvi_enabled,
        phenology_processing_enabled: !!pipelineRequest.phenology_processing_enabled,
        phenology_step3_rice_extent_tif: String(pipelineRequest.phenology_step3_rice_extent_tif || '').trim() || null,
        phenology_composite_days: Number(pipelineRequest.phenology_composite_days || 30),
        phenology_composite_agg: String(pipelineRequest.phenology_composite_agg || 'median'),
        phenology_thresholds: {
          ...DEFAULT_PHENOLOGY_THRESHOLDS,
          ...(pipelineRequest.phenology_thresholds || {}),
        },
        cleanup_raw: pipelineRequest.cleanup_raw !== false,
        cleanup_after_publish: pipelineRequest.cleanup_raw === true,
      };
      const resp = await axios.post(`${apiUrl}/api/pipelines/master`, body, { timeout: 30000 });
      setPipeline(resp.data);
      setPipelineId(resp.data?.id ?? null);
      setPipelineLogs({});
      const flowText = body.phenology_processing_enabled
        ? '1 → 2 → 3 (classification) → 4 (phenology) → publish'
        : '1 → 2 → 3 (classification) → publish';
      setMessage({ type: 'success', text: `Started master pipeline (ID: ${resp.data?.id}). Steps run sequentially: ${flowText}.` });
    } catch (e) {
      const detail = e?.response?.data?.detail;
      const detailText = Array.isArray(detail)
        ? detail.map((d) => `${Array.isArray(d?.loc) ? d.loc.join('.') : 'request'}: ${d?.msg || JSON.stringify(d)}`).join('; ')
        : (typeof detail === 'object' && detail !== null ? JSON.stringify(detail) : detail);
      const errorMsg = e.response
        ? `Server error: ${e.response.status} - ${detailText || e.message}`
        : e.code === 'ECONNABORTED'
        ? 'Request timeout. The API may be busy starting the pipeline.'
        : `Network error: ${e.message}`;
      setMessage({ type: 'error', text: `Failed to start master pipeline: ${errorMsg}` });
      console.error('startMasterPipeline error:', e);
    } finally {
      setPipelineLoading(false);
    }
  };

  // Poll master pipeline
  useEffect(() => {
    if (!pipelineId) return;
    let cancelled = false;
    const apiUrl = API_BASE_URL || '';

    const tick = async () => {
      try {
        const resp = await axios.get(`${apiUrl}/api/pipelines/${pipelineId}`, { timeout: 15000 });
        if (cancelled) return;
        const p = resp.data;
        setPipeline(p);

        const status = (p?.status || '').toLowerCase();
        const results = p?.results || {};
        const steps = Array.isArray(p?.steps) ? p.steps : [];
        const currentStep = Number.isFinite(p?.current_step) ? p.current_step : 0;
        const stepName = steps[currentStep]?.name;
        const jobId = stepName && results[stepName]?.job_id ? results[stepName].job_id : null;
        if (jobId) fetchJobLogs(jobId);

        if (status === 'completed' || status === 'failed' || status === 'cancelled') {
          const jobIds = Object.values(results)
            .map((v) => v?.job_id)
            .filter(Boolean);
          for (const jid of jobIds) fetchJobLogs(jid);
          loadInferenceOutputs();
          if (status === 'completed') {
            loadMasterSchedule();
          }
        }
      } catch (e) {
        console.error('Pipeline poll error:', e);
      }
    };

    tick();
    const interval = setInterval(tick, 5000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
    // We intentionally keep a minimal dependency list; poll uses latest function impls from closure.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pipelineId]);

  // Auto-scroll logs
  useEffect(() => {
    const nodes = document.querySelectorAll('.pipeline-logs-content');
    nodes.forEach((n) => {
      n.scrollTop = n.scrollHeight;
    });
  }, [pipelineLogs]);

  useEffect(() => {
    loadInferenceOutputs();
  }, []);

  const categorized = useMemo(() => {
    const allKeys = Object.keys(editing).sort();
    const out = {};
    Object.keys(groupedVariables).forEach((category) => {
      out[category] = allKeys.filter((key) => groupedVariables[category].includes(key));
    });
    const categorizedKeys = Object.values(out).flat();
    out.Other = allKeys.filter((key) => !categorizedKeys.includes(key));
    return out;
  }, [editing]);

  const pipelineSummary = useMemo(() => {
    if (!pipeline) return null;
    const status = pipeline.status || '';
    const results = pipeline.results || {};
    const steps = Array.isArray(pipeline.steps) ? pipeline.steps : [];
    const currentStep = Number.isFinite(pipeline.current_step) ? pipeline.current_step : 0;
    const currentName = steps[currentStep]?.name || null;
    const riceInferenceStep = steps.find((s) => s.name === 'rice_inference' || s.type === 'rice_inference');
    const riceInferenceResult = riceInferenceStep ? results[riceInferenceStep.name] : null;
    const riceInferenceCompleted = riceInferenceResult?.status === 'completed';
    return {
      id: pipeline.id,
      status,
      results,
      steps,
      current_step: currentStep,
      currentStep,
      currentName,
      riceInferenceCompleted,
      created_at: pipeline.created_at,
      pipeline_name: pipeline.pipeline_name,
      error: pipeline.error,
    };
  }, [pipeline]);

  const hasInferenceOutputs = inferenceOutputs?.exists && Array.isArray(inferenceOutputs?.items) && inferenceOutputs.items.length > 0;
  const hasPublishableInferenceTifs =
    inferenceOutputs?.exists && Array.isArray(inferenceOutputs?.items) && (inferenceOutputs.items || []).some((it) => !it?.is_dir && /_class_xgb\.tif$/i.test(it?.path || ''));
  const hasPublishablePhenologyTifs =
    phenologyOutputs?.exists && Array.isArray(phenologyOutputs?.items) && (phenologyOutputs.items || []).some((it) => !it?.is_dir && /\.tif$/i.test(it?.path || ''));

  const step1Completed = String(step1Pipeline?.status || '').toLowerCase() === 'completed';
  const step2Completed = String(step2Pipeline?.status || '').toLowerCase() === 'completed';
  const step3CompletedStatus = String(step3Pipeline?.status || '').toLowerCase() === 'completed';
  const step4Completed = String(step4Pipeline?.status || '').toLowerCase() === 'completed';

  const step2Enabled = step1Completed || hasInferenceOutputs || availableStep1JobIds.length > 0;
  // Allow Step 3 when a completed Step 2 selection is available in dropdown.
  const step3Enabled = step2Completed || hasInferenceOutputs || availableStep2JobIds.length > 0;
  const step4Enabled = step3CompletedStatus || hasPublishableInferenceTifs || availableStep3JobIds.length > 0;
  const geoserverEnabled = step3CompletedStatus || step4Completed || hasPublishableInferenceTifs || hasPublishablePhenologyTifs;

  if (loading) {
    return (
      <div className="loading-container">
        <div className="spinner"></div>
        <p>Loading configuration...</p>
      </div>
    );
  }

  return (
    <div className="config-manager bg-slate-50 min-h-screen">
      <div className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
        <AppTabNav />

        {activeTab === 'admin' && isAdmin ? (
          <div className="flex items-start gap-3 rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-800 shadow-sm">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" aria-hidden />
            <span>
              <strong>Admin Access Enabled:</strong> Changes made here update runtime environment
              overrides in real-time. Handle sensitive credentials carefully.
            </span>
          </div>
        ) : null}

        {activeTab === 'admin' && isAdmin ? (
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <h2 className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-500">
                  <Settings className="h-3.5 w-3.5 text-amber-600" aria-hidden />
                  System &amp; API Config (.env)
                </h2>
                <p className="mt-1 text-xs text-slate-500">
                  Edits update <code className="rounded bg-slate-100 px-1 font-mono">config_vars</code> and
                  the project <code className="rounded bg-slate-100 px-1 font-mono">.env</code> file.
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" size="sm" onClick={() => setShowResetConfirm(true)}>
                  Reset
                </Button>
                <Button size="sm" onClick={() => setShowSaveConfirm(true)} disabled={saving}>
                  {saving ? 'Saving...' : 'Save to Database'}
                </Button>
              </div>
            </div>
          </div>
        ) : null}

      <Dialog open={showResetConfirm} onOpenChange={setShowResetConfirm}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Reset unsaved changes?</DialogTitle>
            <DialogDescription>
              This will discard all unsaved edits in the Environment Variables panel and restore the latest loaded values.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2 sm:gap-0">
            <Button variant="outline" onClick={() => setShowResetConfirm(false)}>
              Cancel
            </Button>
            <Button
              className="bg-amber-600 text-white hover:bg-amber-500"
              onClick={() => {
                handleReset();
                setShowResetConfirm(false);
              }}
            >
              Confirm Reset
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={showSaveConfirm}
        onOpenChange={(open) => {
          if (!open && saving) return;
          setShowSaveConfirm(open);
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Save configuration to database?</DialogTitle>
            <DialogDescription>
            This will persist current environment variable edits to <code>config_vars</code> and the
            project <code>.env</code> file, then apply them to new runs.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2 sm:gap-0">
            <Button variant="outline" onClick={() => setShowSaveConfirm(false)} disabled={saving}>
              Cancel
            </Button>
            <Button
              onClick={async () => {
                await handleSave();
                setShowSaveConfirm(false);
              }}
              disabled={saving}
            >
              {saving ? 'Saving...' : 'Confirm Save'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AppToast
        open={showToast && !!message.text}
        type={message.type}
        message={message.text}
        delayMs={message.type === 'error' ? 9000 : 3000}
        autohide={message.type !== 'error'}
        onClose={() => {
          setShowToast(false);
          setMessage({ type: '', text: '' });
        }}
      />

      <div className="config-wrapper">
        {activeTab === 'admin' && isAdmin ? (
          <NavSidebar
            categorized={categorized}
            activeGroup={activeGroup}
            showMobileNav={showMobileNav}
            setShowMobileNav={setShowMobileNav}
            scrollToGroup={scrollToGroup}
            envOnly
          />
        ) : null}

        <div className="config-content">
          {(activeTab === 'ops' || activeTab === 'models') && (
            <PipelinePanel
              viewMode={activeTab === 'models' ? 'models' : 'ops'}
              getGroupId={getGroupId}
              pipelineId={pipelineId}
              pipelineSummary={pipelineSummary}
              pipeline={pipeline}
              pipelineLoading={pipelineLoading}
              recentPipelines={recentPipelines}
              step1Pipeline={step1Pipeline}
              step2Pipeline={step2Pipeline}
              step3Pipeline={step3Pipeline}
              step4Pipeline={step4Pipeline}
              step1Loading={step1Loading}
              step2Loading={step2Loading}
              step3Loading={step3Loading}
              step4Loading={step4Loading}
              geoserverPublishing={geoserverPublishing}
              geoserverEnabled={geoserverEnabled}
              hasPublishableInferenceTifs={hasPublishableInferenceTifs}
              inferenceOutputs={inferenceOutputs}
              deletingOutputs={deletingOutputs}
              onDeleteInferenceOutputs={deleteInferenceOutputs}
              onRefreshOutputs={() => loadInferenceOutputs({ showToast: true })}
              pipelineRequest={pipelineRequest}
              setPipelineRequest={setPipelineRequest}
              districts={districts}
              districtsLoading={districtsLoading}
              autoSaveConfigUpdates={autoSaveConfigUpdates}
              slugifyAoiNames={slugifyAoiNames}
              scheduleTime={scheduleTime}
              setScheduleTime={setScheduleTime}
              scheduleTimezone={scheduleTimezone}
              scheduleTimezoneLabel={scheduleTimezoneLabel}
              displayTimezone={displayTimezone}
              scheduleNextRunTime={scheduleNextRunTime}
              scheduleCheckpoint={scheduleCheckpoint}
              scheduleNextWindow={scheduleNextWindow}
              scheduleLocked={scheduleLocked}
              setScheduleLocked={setScheduleLocked}
              scheduleSaving={scheduleSaving}
              applyMasterSchedule={applyMasterSchedule}
              frequencyLocked={frequencyLocked}
              setFrequencyLocked={setFrequencyLocked}
              autoRunEnabled={autoRunEnabled}
              setAutoRunEnabled={setAutoRunEnabled}
              disableMasterSchedule={disableMasterSchedule}
              startMasterPipeline={startMasterPipeline}
              variables={variables}
              runStep1={runStep1}
              runStep2={runStep2}
              runStep3={runStep3}
              runStep4={runStep4}
              publishToGeoServer={publishToGeoServer}
              hasPublishablePhenologyTifs={hasPublishablePhenologyTifs}
              availableStep1JobIds={availableStep1JobIds}
              availableStep2JobIds={availableStep2JobIds}
              availableStep3JobIds={availableStep3JobIds}
              selectedStep1JobId={selectedStep1JobId}
              setSelectedStep1JobId={setSelectedStep1JobId}
              selectedStep2JobId={selectedStep2JobId}
              setSelectedStep2JobId={setSelectedStep2JobId}
              selectedStep3JobId={selectedStep3JobId}
              setSelectedStep3JobId={setSelectedStep3JobId}
              step2Enabled={step2Enabled}
              step3Enabled={step3Enabled}
              step4Enabled={step4Enabled}
              step4Completed={step4Completed}
              pipelineLogs={pipelineLogs}
              fetchJobLogs={fetchJobLogs}
              cancelingPipelineId={cancelingPipelineId}
              onCancelPipeline={cancelPipeline}
              trainingSamplesMeta={trainingSamplesMeta}
              trainingSamplesLoading={trainingSamplesLoading}
              onRefreshTrainingSamplesMeta={loadTrainingSamplesMeta}
              onUploadTrainingSamplesZip={uploadTrainingSamplesZip}
              onSelectTrainingSamplesDataset={selectTrainingSamplesDataset}
              trainingSamplesUploading={trainingSamplesUploading}
              trainingSamplesUploadFile={trainingSamplesUploadFile}
              setTrainingSamplesUploadFile={setTrainingSamplesUploadFile}
            />
          )}

          {activeTab === 'validation' ? (
            <ValidationPage
              pipelineAoi={pipelineRequest.aoi}
              pipelineYears={pipelineRequest.years}
              onPipelineYearsChange={(years) =>
                setPipelineRequest((prev) => ({ ...prev, years: String(years) }))
              }
            />
          ) : null}

          {activeTab === 'admin' && isAdmin ? (
            <div className="space-y-8">
              <StorageCleanupPanel
                autoCleanupEnabled={parseBoolConfig(
                  editing.AUTO_CLEANUP_INTERMEDIATE ?? variables.AUTO_CLEANUP_INTERMEDIATE,
                  false,
                )}
                onAutoCleanupChange={(checked) => {
                  const value = checked ? 'true' : 'false';
                  setEditing((prev) => ({ ...prev, AUTO_CLEANUP_INTERMEDIATE: value }));
                  setPipelineRequest((prev) => ({ ...prev, cleanup_raw: checked }));
                  autoSaveConfigUpdates(
                    { AUTO_CLEANUP_INTERMEDIATE: value },
                    checked
                      ? 'Auto-cleanup enabled — intermediates purge after publish'
                      : 'Auto-cleanup disabled',
                  );
                }}
                onMessage={(msg) => {
                  setMessage(msg);
                  if (msg?.type === 'success') {
                    loadInferenceOutputs({ showToast: false }).catch(() => {});
                  }
                }}
              />
              <VariablesPanel
                categorized={categorized}
                getGroupId={getGroupId}
                editing={editing}
                schema={schema}
                getVariableInfo={getVariableInfo}
                handleChange={handleChange}
                handleDelete={handleDelete}
              />
            </div>
          ) : null}

        </div>
      </div>

      <button className="back-to-top" onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })} aria-label="Back to top">
        ↑
      </button>

      <div className="config-footer">
        {activeTab === 'admin' && isAdmin ? (
          <p className="help-text">
            Changes are written to the database (<code>config_vars</code>) and the project{' '}
            <code>.env</code> file, then applied to new pipeline runs immediately. Running jobs are not
            affected.
          </p>
        ) : null}
      </div>
      </div>
    </div>
  );
};

export default ConfigManagerApp;
