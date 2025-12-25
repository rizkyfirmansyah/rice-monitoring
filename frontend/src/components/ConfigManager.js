import React, { useState, useEffect, useMemo, useRef } from 'react';
import axios from 'axios';
import Select from 'react-select';
import './ConfigManager.css';

// Use relative URL in development (proxy) or absolute URL in production
const API_BASE_URL = process.env.REACT_APP_API_URL || 
  (process.env.NODE_ENV === 'production' ? '' : 'http://localhost:8000');

// Hide runtime-managed variables from the UI.
// These are now stored/managed server-side (Postgres config_vars) and should not be edited from the browser.
const HIDDEN_PREFIXES = ['BALI_'];
const HIDDEN_KEYS = ['AOI_SLUG'];

const isHiddenKey = (key) => {
  if (!key) return false;
  const k = String(key);
  if (HIDDEN_KEYS.includes(k)) return true;
  return HIDDEN_PREFIXES.some((p) => k.startsWith(p));
};

const filterHiddenVars = (varsObj) => {
  const out = {};
  const src = varsObj || {};
  Object.keys(src).forEach((k) => {
    if (isHiddenKey(k)) return;
    out[k] = src[k];
  });
  return out;
};

// Define groupedVariables outside component so it's accessible in useEffect
const groupedVariables = {
  'Database': [
    'DATABASE_URL', 'POSTGRES_USER', 'POSTGRES_PASSWORD', 'POSTGRES_DB', 'POSTGRES_PORT'
  ],
  'Paths & Directories': [
    'WORKDIR_SENTINEL', 'WORKDIR', 'BALI_BASE_DIR', 'BASE_ENV_FILE'
  ],
  'Sentinel-1 Configuration': [
    'S1_INDIR', 'S1_OUTDIR'
  ],
  'Shapefiles': [
    'SUB_PROVINCE_SHP_PATH', 'PROVINCE_SHP_PATH'
  ],
  'Data Processing': [
    'HLS_YEAR', 'DATA_YEAR', 'DATA_YEAR_INFERENCE', 'HLS_DATA_DIR',
    'INTERSECTION_THRESHOLD', 'SENSOR', 'FREQUENCY', 'INDEX'
  ],
  'Model Configuration': [
    'XGB_MODEL_PATH'
  ],
  'Redis': [
    'REDIS_HOST', 'REDIS_PORT', 'REDIS_DB', 'REDIS_PASSWORD', 'REDIS_URL'
  ],
  'API & Services': [
    'API_HOST', 'API_PORT', 'API_RELOAD', 'LOG_LEVEL'
  ],
  'GeoServer': [
    'GEOSERVER_URL', 'GEOSERVER_INTERNAL_URL', 'GEOSERVER_PUBLIC_URL', 'GEOSERVER_USERNAME', 'GEOSERVER_PASSWORD',
    'GEOSERVER_WORKSPACE', 'GEOSERVER_STORE_NAME', 'GEOSERVER_PORT'
  ],
  'Other': []
};

const ConfigManager = () => {
  const [variables, setVariables] = useState({});
  const [schema, setSchema] = useState({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState({ type: '', text: '' });
  const [editing, setEditing] = useState({});
  const [activeGroup, setActiveGroup] = useState(null);
  const [showMobileNav, setShowMobileNav] = useState(false);

  // Master pipeline UI state
  const [pipelineRequest, setPipelineRequest] = useState({
    include_training: false,
    aoi: [],  // Changed to array for multiselect
    years: '',
    months: [], // Month numbers [1..12]
    sentinel_option: 'fetch',
    sensor: 'sentinel30',
    frequency: 30,
    index: 'NDVI',
    collection: ['s1'], // Collection type: s1, s2, HLSS30, HLSL30, etc. (array for multiselect)
    time_bounds: null // For HLS collections: [startDate, endDate]
  });
  const [pipelineId, setPipelineId] = useState(null);
  const [pipeline, setPipeline] = useState(null);
  const [pipelineLoading, setPipelineLoading] = useState(false);
  const [pipelineLogs, setPipelineLogs] = useState({}); // jobId -> formatted entries (array) OR legacy text
  const [inferenceOutputs, setInferenceOutputs] = useState({ exists: false, base_dir: '', items: [] });
  const [districts, setDistricts] = useState([]);
  const [districtsLoading, setDistrictsLoading] = useState(false);
  const [geoserverPublishing, setGeoserverPublishing] = useState(false);
  const [geoserverUrl, setGeoserverUrl] = useState(null);
  const [geoserverLayers, setGeoserverLayers] = useState([]);
  const [deletingOutputs, setDeletingOutputs] = useState(false);

  // Master pipeline schedule (API-side scheduler; runs automatically)
  const [scheduleTime, setScheduleTime] = useState('01:00'); // HH:MM (24h)
  const [scheduleTimezone, setScheduleTimezone] = useState('UTC');
  const [scheduleNextRunTime, setScheduleNextRunTime] = useState(null);
  const [scheduleLocked, setScheduleLocked] = useState(true);
  const [scheduleSaving, setScheduleSaving] = useState(false);
  
  // Individual step pipelines
  const [step1Pipeline, setStep1Pipeline] = useState(null);
  const [step2Pipeline, setStep2Pipeline] = useState(null);
  const [step3Pipeline, setStep3Pipeline] = useState(null);
  const [step1Loading, setStep1Loading] = useState(false);
  const [step2Loading, setStep2Loading] = useState(false);
  const [step3Loading, setStep3Loading] = useState(false);
  const aoiAutoSaveTimerRef = useRef(null);
  
  // Job ID selection for steps 2 and 3
  const [availableStep1JobIds, setAvailableStep1JobIds] = useState([]);
  const [availableStep2JobIds, setAvailableStep2JobIds] = useState([]);
  const [selectedStep1JobId, setSelectedStep1JobId] = useState(null);
  const [selectedStep2JobId, setSelectedStep2JobId] = useState(null);
  
  // Toggle state for pipeline output items
  const [expandedOutputItems, setExpandedOutputItems] = useState(new Set());
  // Toggle state for pipeline outputs section
  const [isOutputsExpanded, setIsOutputsExpanded] = useState(false);

  useEffect(() => {
    loadConfig();
    loadSchema();
    loadDistricts();
    loadMasterSchedule();
  }, []);

  const loadMasterSchedule = async () => {
    try {
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.get(`${apiUrl}/api/pipelines/master/schedule`, { timeout: 10000 });
      const data = resp.data || {};
      setScheduleTime(data.scheduled_time || '01:00');
      // Use the existing "Frequency (days)" input as the repeat interval for scheduling as well.
      if (data.interval_days != null) {
        setPipelineRequest((prev) => ({ ...prev, frequency: Number(data.interval_days) }));
      }
      setScheduleTimezone(data.timezone || 'UTC');
      setScheduleNextRunTime(data.next_run_time || null);
      setScheduleLocked(true);
    } catch (e) {
      // Non-fatal: keep defaults
      console.error('Failed to load master pipeline schedule:', e);
    }
  };

  const applyMasterSchedule = async () => {
    if (!scheduleTime) {
      setMessage({ type: 'error', text: 'Please set a schedule time (HH:MM) first.' });
      return;
    }
    try {
      setScheduleSaving(true);
      setMessage({ type: '', text: '' });
      const apiUrl = API_BASE_URL || '';
      const intervalDays = Number(pipelineRequest.frequency || 30);
      const resp = await axios.post(
        `${apiUrl}/api/pipelines/master/schedule`,
        { scheduled_time: scheduleTime, interval_days: intervalDays },
        { timeout: 15000, headers: { 'Content-Type': 'application/json' } }
      );
      const data = resp.data || {};
      setScheduleTime(data.scheduled_time || scheduleTime);
      if (data.interval_days != null) {
        setPipelineRequest((prev) => ({ ...prev, frequency: Number(data.interval_days) }));
      }
      setScheduleTimezone(data.timezone || scheduleTimezone || 'UTC');
      setScheduleNextRunTime(data.next_run_time || null);
      setScheduleLocked(true);
      setMessage({ type: 'success', text: data.message || `Schedule saved: ${scheduleTime} every ${intervalDays} days` });
      setTimeout(() => setMessage({ type: '', text: '' }), 3000);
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
    if (Object.keys(editing).length === 0) return; // Wait for data
    
    const handleScroll = () => {
      const backToTopBtn = document.querySelector('.back-to-top');
      if (backToTopBtn) {
        if (window.pageYOffset > 300) {
          backToTopBtn.classList.add('visible');
        } else {
          backToTopBtn.classList.remove('visible');
        }
      }
      
      // Calculate categorized groups
      const allKeys = Object.keys(editing).sort();
      const categorized = {};
      
      Object.keys(groupedVariables).forEach(category => {
        categorized[category] = allKeys.filter(key => 
          groupedVariables[category].includes(key)
        );
      });
      
      const categorizedKeys = Object.values(categorized).flat();
      categorized['Other'] = allKeys.filter(key => !categorizedKeys.includes(key));
      
      // Update active group based on scroll position (include Master Pipeline panel)
      const groups = ['Master Pipeline', ...Object.keys(categorized).filter(cat => categorized[cat].length > 0)];
      const scrollPosition = window.pageYOffset + 150; // Offset for header
      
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
      // Use relative URL to leverage proxy in development
      const apiUrl = API_BASE_URL || '';
      const response = await axios.get(`${apiUrl}/api/config`, {
        timeout: 10000, // 10 second timeout
        headers: {
          'Content-Type': 'application/json',
        }
      });
      setVariables(response.data.variables || {});
      // Hide runtime-managed keys (BALI_* / AOI_SLUG) from the editor UI.
      setEditing(filterHiddenVars(response.data.variables || {}));
    } catch (error) {
      const errorMsg = error.response 
        ? `Server error: ${error.response.status} - ${error.response.data?.detail || error.message}`
        : error.code === 'ECONNABORTED'
        ? 'Request timeout. Is the API server running?'
        : `Network error: ${error.message}. Make sure the API server is running on port 8000.`;
      setMessage({
        type: 'error',
        text: `Failed to load configuration: ${errorMsg}`
      });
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
        headers: {
          'Content-Type': 'application/json',
        }
      });
      setSchema(response.data.variables || {});
    } catch (error) {
      console.error('Failed to load schema:', error);
      // Schema failure is not critical, continue without it
    }
  };

  const handleChange = (key, value) => {
    setEditing(prev => ({
      ...prev,
      [key]: value
    }));
  };

  // Match rice-mapper slug behavior: remove spaces in each AOI name and join by '-'
  const slugifyAoiNames = (names) =>
    (Array.isArray(names) ? names : String(names || '').split(','))
      .map(s => String(s).trim().replace(/\s+/g, ''))
      .filter(Boolean)
      .join('-');

  const applyAoiPlaceholders = (cfg, aoiSlug) => {
    // Replace legacy placeholders in all string values so .env becomes concrete immediately.
    // We support both <AOI_SLUG> and <AOI> (treat <AOI> as the slug as well).
    const out = { ...cfg };
    Object.keys(out).forEach((k) => {
      const v = out[k];
      if (typeof v === 'string' && v) {
        out[k] = v
          .replaceAll('<AOI_SLUG>', aoiSlug)
          .replaceAll('<AOI>', aoiSlug);
      }
    });
    return out;
  };

  const autoSaveConfig = async (nextEditing, reason = 'Configuration updated') => {
    // Debounced save to avoid spamming the API while user clicks around.
    if (aoiAutoSaveTimerRef.current) clearTimeout(aoiAutoSaveTimerRef.current);
    aoiAutoSaveTimerRef.current = setTimeout(async () => {
      try {
        const apiUrl = API_BASE_URL || '';
        const resp = await axios.post(`${apiUrl}/api/config`, nextEditing, {
          timeout: 10000,
          headers: { 'Content-Type': 'application/json' }
        });
        setVariables(resp.data.variables || nextEditing);
        setEditing(resp.data.variables || nextEditing);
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

  const autoSaveConfigUpdates = async (updates, reason = 'Configuration updated') => {
    // Debounced save for small patch updates (preferred).
    if (aoiAutoSaveTimerRef.current) clearTimeout(aoiAutoSaveTimerRef.current);
    aoiAutoSaveTimerRef.current = setTimeout(async () => {
      try {
        const apiUrl = API_BASE_URL || '';
        const resp = await axios.post(`${apiUrl}/api/config`, updates, {
          timeout: 10000,
          headers: { 'Content-Type': 'application/json' }
        });
        // Keep full variables from server response, but keep editor filtered.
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
      const response = await axios.post(`${apiUrl}/api/config`, editing, {
        timeout: 10000,
        headers: {
          'Content-Type': 'application/json',
        }
      });
      
      setVariables(response.data.variables);
      setMessage({
        type: 'success',
        text: response.data.message || 'Configuration saved successfully!'
      });
      
      // Clear message after 3 seconds
      setTimeout(() => setMessage({ type: '', text: '' }), 3000);
    } catch (error) {
      const errorMsg = error.response 
        ? `Server error: ${error.response.status} - ${error.response.data?.detail || error.message}`
        : error.code === 'ECONNABORTED'
        ? 'Request timeout. Please try again.'
        : `Network error: ${error.message}. Make sure the API server is running.`;
      setMessage({
        type: 'error',
        text: `Failed to save configuration: ${errorMsg}`
      });
      console.error('Save error:', error);
    } finally {
      setSaving(false);
    }
  };

  const handleReset = () => {
    setEditing(variables);
    setMessage({ type: '', text: '' });
  };

  const handleAddNew = () => {
    const newKey = prompt('Enter variable name:');
    if (newKey && newKey.trim()) {
      setEditing(prev => ({
        ...prev,
        [newKey.trim()]: ''
      }));
    }
  };

  const handleDelete = (key) => {
    if (window.confirm(`Are you sure you want to delete ${key}?`)) {
      const newEditing = { ...editing };
      delete newEditing[key];
      setEditing(newEditing);
    }
  };

  const getVariableInfo = (key) => {
    return schema[key] || {
      description: '',
      type: 'string',
      default: '',
      required: false,
      sensitive: false
    };
  };

  const scrollToGroup = (category) => {
    const element = document.getElementById(`group-${category.replace(/\s+/g, '-').toLowerCase()}`);
    if (element) {
      const headerOffset = 100; // Offset for sticky header
      const elementPosition = element.getBoundingClientRect().top;
      const offsetPosition = elementPosition + window.pageYOffset - headerOffset;

      window.scrollTo({
        top: offsetPosition,
        behavior: 'smooth'
      });
      setActiveGroup(category);
      setShowMobileNav(false); // Close mobile nav after selection
    }
  };

  const getGroupId = (category) => {
    return `group-${category.replace(/\s+/g, '-').toLowerCase()}`;
  };

  const parseCsvInts = (value) => {
    if (!value || !String(value).trim()) return null;
    const parts = String(value).split(',').map(s => s.trim()).filter(Boolean);
    const ints = parts.map(x => parseInt(x, 10)).filter(n => Number.isFinite(n));
    return ints.length ? ints : null;
  };

  const monthOptions = [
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
  ];

  const allMonthsValue = Array.from({ length: 12 }, (_, i) => i + 1);
  const monthsSelectOptions = [
    {
      label: 'Quick pick',
      options: [{ value: '__ALL_MONTHS__', label: 'All months (1–12)' }],
    },
    {
      label: 'Months',
      options: monthOptions,
    },
  ];

  const formatMonths = (months) => {
    if (!months) return null;
    const monthNames = [
      'January', 'February', 'March', 'April', 'May', 'June',
      'July', 'August', 'September', 'October', 'November', 'December'
    ];
    
    if (Array.isArray(months)) {
      return months.map(m => {
        const monthNum = typeof m === 'string' ? parseInt(m.trim(), 10) : m;
        if (monthNum >= 1 && monthNum <= 12) {
          return monthNames[monthNum - 1];
        }
        return String(m);
      }).join(', ');
    } else if (typeof months === 'string') {
      // Handle comma-separated string like "1,2,3"
      const monthNums = months.split(',').map(m => parseInt(m.trim(), 10)).filter(n => n >= 1 && n <= 12);
      return monthNums.map(m => monthNames[m - 1]).join(', ');
    } else {
      const monthNum = parseInt(months, 10);
      if (monthNum >= 1 && monthNum <= 12) {
        return monthNames[monthNum - 1];
      }
      return String(months);
    }
  };

  const deleteInferenceOutputs = async () => {
    // Confirmation dialog
    const baseDir = inferenceOutputs?.base_dir || '/app/data/results/inference';
    const itemCount = inferenceOutputs?.items?.length || 0;
    const confirmMessage = `Are you sure you want to delete all ${itemCount} items in:\n${baseDir}\n\nThis action cannot be undone.`;
    
    if (!window.confirm(confirmMessage)) {
      return;
    }

    try {
      setDeletingOutputs(true);
      setMessage({ type: '', text: '' });
      
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.delete(`${apiUrl}/api/results/inference`, { timeout: 30000 });
      
      setMessage({ 
        type: 'success', 
        text: resp.data?.message || 'Successfully deleted all inference outputs' 
      });
      
      // Clear the outputs from state
      setInferenceOutputs({ exists: false, base_dir: baseDir, items: [] });
      
      // Clear message after 3 seconds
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

  const loadInferenceOutputs = async () => {
    try {
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.get(`${apiUrl}/api/results/inference`, { timeout: 15000 });
      setInferenceOutputs(resp.data || { exists: false, base_dir: '', items: [] });
      
      // Also refresh pipeline statuses for master pipeline and sequential steps
      try {
        // Fetch latest pipelines
        const pipelinesResp = await axios.get(`${apiUrl}/api/pipelines`, { 
          timeout: 15000,
          params: { limit: 50 } // Get recent pipelines
        });
        
        const pipelines = Array.isArray(pipelinesResp.data) ? pipelinesResp.data : [];
        
        // Refresh master pipeline if pipelineId exists
        if (pipelineId) {
          try {
            const masterResp = await axios.get(`${apiUrl}/api/pipelines/${pipelineId}`, { timeout: 15000 });
            setPipeline(masterResp.data);
          } catch (e) {
            console.error('Failed to refresh master pipeline:', e);
          }
        }
        
        // Find the most recent pipeline for each step
        const step1Pipelines = pipelines.filter(p => 
          p.pipeline_name === 'step1_sentinel_download' || 
          (p.steps && Array.isArray(p.steps) && p.steps.some(s => s.type === 'sentinel_download'))
        );
        const step2Pipelines = pipelines.filter(p => 
          p.pipeline_name === 'step2_rs_preprocessing' || 
          (p.steps && Array.isArray(p.steps) && p.steps.some(s => s.type === 'rs_preprocessing'))
        );
        const step3Pipelines = pipelines.filter(p => 
          p.pipeline_name === 'step3_rice_inference' || 
          (p.steps && Array.isArray(p.steps) && p.steps.some(s => s.type === 'rice_inference'))
        );
        
        // Extract job IDs from completed Step 1 pipelines
        const completedStep1Pipelines = step1Pipelines
          .filter(p => p.status?.toLowerCase() === 'completed')
          .sort((a, b) => new Date(b.created_at) - new Date(a.created_at));
        
        const step1JobIds = [];
        
        // Fetch full pipeline details in parallel to get config info
        const pipelineDetailsPromises = completedStep1Pipelines.map(async (p) => {
          try {
            // Fetch full pipeline details to get config
            const fullPipelineResp = await axios.get(`${apiUrl}/api/pipelines/${p.id}`, { timeout: 10000 });
            return { pipeline: p, fullPipeline: fullPipelineResp.data || p };
          } catch (e) {
            console.error(`Failed to fetch full pipeline ${p.id}:`, e);
            return { pipeline: p, fullPipeline: p }; // Fallback to basic pipeline info
          }
        });
        
        const pipelineDetailsResults = await Promise.all(pipelineDetailsPromises);
        
        pipelineDetailsResults.forEach(({ pipeline: p, fullPipeline }) => {
            
            // Extract config information from pipeline steps
            let aoi = null;
            let collection = null;
            let years = null;
            let months = null;
            
            if (fullPipeline.steps && Array.isArray(fullPipeline.steps)) {
              const sentinelStep = fullPipeline.steps.find(s => s.type === 'sentinel_download' || s.name === 'sentinel_download');
              if (sentinelStep && sentinelStep.config) {
                const config = sentinelStep.config;
                // Try to get AOI from config (could be in different formats)
                aoi = config.aoi || config.AOI || null;
                collection = config.collection || config.COLLECTION || null;
                years = config.years || config.YEARS || null;
                months = config.months || config.MONTHS || null;
                
                // Format years
                if (Array.isArray(years)) {
                  years = years.join(', ');
                } else if (years) {
                  years = String(years);
                }
                // Format months - convert numbers to month names
                months = formatMonths(months);
                
                // Format AOI
                if (Array.isArray(aoi)) {
                  aoi = aoi.join(', ');
                } else if (aoi) {
                  aoi = String(aoi);
                }
                
                // Format collection
                if (Array.isArray(collection)) {
                  collection = collection.join(', ');
                } else if (collection) {
                  collection = String(collection);
                }
              }
            }
            
            // Build info string in format: AOI, Collection (Years - Months)
            const mainParts = [];
            if (aoi) mainParts.push(aoi);
            if (collection) mainParts.push(collection);
            
            const timeParts = [];
            if (years) timeParts.push(years);
            if (months) timeParts.push(months);
            
            let infoStr = '';
            if (mainParts.length > 0) {
              infoStr = mainParts.join(', ');
            }
            if (timeParts.length > 0) {
              infoStr += (infoStr ? ' ' : '') + `(${timeParts.join(' - ')})`;
            }
            infoStr = infoStr ? ` - ${infoStr}` : '';
            
            // Extract job IDs from pipeline results
            if (fullPipeline.results) {
              Object.entries(fullPipeline.results).forEach(([stepName, result]) => {
                if (result.job_id) {
                  step1JobIds.push({
                    value: result.job_id,
                    label: `Job ${result.job_id} - ${stepName} (Pipeline ${p.id}${infoStr})`
                  });
                }
              });
            }
            // Also add pipeline ID as an option (most recent first)
            if (p.id && !step1JobIds.some(j => j.value === `pipeline_${p.id}`)) {
              step1JobIds.push({
                value: `pipeline_${p.id}`,
                label: `Pipeline ${p.id} - All jobs${infoStr}`
              });
            }
        });
        // Remove duplicates based on value
        const uniqueStep1JobIds = step1JobIds.filter((job, index, self) =>
          index === self.findIndex(j => j.value === job.value)
        );
        setAvailableStep1JobIds(uniqueStep1JobIds);
        
        // Extract job IDs from completed Step 2 pipelines
        const completedStep2Pipelines = step2Pipelines
          .filter(p => p.status?.toLowerCase() === 'completed')
          .sort((a, b) => new Date(b.created_at) - new Date(a.created_at));
        
        const step2JobIds = [];
        completedStep2Pipelines.forEach(p => {
          if (p.results) {
            Object.entries(p.results).forEach(([stepName, result]) => {
              if (result.job_id) {
                step2JobIds.push({
                  value: result.job_id,
                  label: `Job ${result.job_id} - ${stepName} (Pipeline ${p.id}, ${new Date(p.created_at).toLocaleDateString()})`
                });
              }
            });
          }
          // Also add pipeline ID as an option (most recent first)
          if (p.id && !step2JobIds.some(j => j.value === `pipeline_${p.id}`)) {
            step2JobIds.push({
              value: `pipeline_${p.id}`,
              label: `Pipeline ${p.id} - All jobs (${new Date(p.created_at).toLocaleDateString()})`
            });
          }
        });
        // Remove duplicates based on value
        const uniqueStep2JobIds = step2JobIds.filter((job, index, self) =>
          index === self.findIndex(j => j.value === job.value)
        );
        setAvailableStep2JobIds(uniqueStep2JobIds);
        
        // Update with most recent pipeline for each step (if exists)
        if (step1Pipelines.length > 0) {
          const latestStep1 = step1Pipelines.sort((a, b) => 
            new Date(b.created_at) - new Date(a.created_at)
          )[0];
          setStep1Pipeline(latestStep1);
          // Auto-select latest completed Step 1 job ID if available
          if (step1JobIds.length > 0 && !selectedStep1JobId) {
            setSelectedStep1JobId(step1JobIds[0].value);
          }
          // Restart polling if this step is running
          if (latestStep1.status?.toLowerCase() === 'running' && latestStep1.id) {
            pollPipelineStatus(latestStep1.id, setStep1Pipeline, 'Step 1');
          }
        }
        
        if (step2Pipelines.length > 0) {
          const latestStep2 = step2Pipelines.sort((a, b) => 
            new Date(b.created_at) - new Date(a.created_at)
          )[0];
          setStep2Pipeline(latestStep2);
          // Auto-select latest completed Step 2 job ID if available
          if (step2JobIds.length > 0 && !selectedStep2JobId) {
            setSelectedStep2JobId(step2JobIds[0].value);
          }
          // Restart polling if this step is running
          if (latestStep2.status?.toLowerCase() === 'running' && latestStep2.id) {
            pollPipelineStatus(latestStep2.id, setStep2Pipeline, 'Step 2');
          }
        }
        
        if (step3Pipelines.length > 0) {
          const latestStep3 = step3Pipelines.sort((a, b) => 
            new Date(b.created_at) - new Date(a.created_at)
          )[0];
          setStep3Pipeline(latestStep3);
          // Restart polling if this step is running
          if (latestStep3.status?.toLowerCase() === 'running' && latestStep3.id) {
            pollPipelineStatus(latestStep3.id, setStep3Pipeline, 'Step 3');
          }
        }
      } catch (e) {
        // Non-fatal; just log the error
        console.error('Failed to refresh pipeline statuses:', e);
      }
    } catch (e) {
      // Non-fatal; show in console
      console.error('Failed to load inference outputs:', e);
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
    
    // Clear interval after 30 minutes
    setTimeout(() => clearInterval(pollInterval), 1800000);
  };

  const runStep1 = async () => {
    try {
      setStep1Loading(true);
      setMessage({ type: '', text: '' });
      
      const apiUrl = API_BASE_URL || '';
      const defaultBounds = [[114.431628, -8.061622], [115.712436, -8.849259]];
      // Handle collection as array (multiselect) or single value (backward compatibility)
      const collections = Array.isArray(pipelineRequest.collection) 
        ? (pipelineRequest.collection.length > 0 ? pipelineRequest.collection : ['s1'])
        : [pipelineRequest.collection || 's1'];

      // Prefer absolute workdirs inside containers to avoid cwd resolution issues.
      const baseDir = variables.BALI_BASE_DIR || variables.DATA_BASE_DIR || '/app/data';
      const sentinelWorkdir = variables.WORKDIR_SENTINEL || `${baseDir.replace(/\/$/, '')}/sentinel_downloads`;

      // Unified Step 1 payload: backend routes each collection internally and writes
      // everything under /app/data/sentinel_downloads/<collection>/<year> (and hls/<year>).
      const years = parseCsvInts(pipelineRequest.years) || [2024];
      const months = (Array.isArray(pipelineRequest.months) && pipelineRequest.months.length)
        ? pipelineRequest.months
        : Array.from({ length: 12 }, (_, i) => i + 1);

      const body = {
        name: "step1_sentinel_download",
        steps: [
          {
            name: "sentinel_download",
            type: "sentinel_download",
            config: {
              aoi: pipelineRequest.aoi && pipelineRequest.aoi.length > 0 ? pipelineRequest.aoi : null,
              workdir: sentinelWorkdir,
              bounds: defaultBounds,
              years: years,
              months: months,
              collection: collections.length === 1 ? collections[0] : collections,
              // Carry forward step params so they are stored on the Job row and can be reused by later steps.
              frequency: Number(pipelineRequest.frequency || 30),
              index: pipelineRequest.index || 'NDVI',
              sensor: pipelineRequest.sensor || 'sentinel30',
              search_method: "intersect",
              overlap: 25.0,
              option: pipelineRequest.sentinel_option || 'fetch',
              // Optional: users can still provide explicit TIME_BOUNDS for HLS/ECO in the future.
              time_bounds: pipelineRequest.time_bounds || null,
            }
          }
        ]
      };
      
      const resp = await axios.post(`${apiUrl}/api/pipelines`, body, { timeout: 60000 });
      setStep1Pipeline(resp.data);
      setMessage({ type: 'success', text: `Step 1 (Download) started (Pipeline ID: ${resp.data?.id})` });
      
      // Poll for completion
      pollPipelineStatus(resp.data?.id, setStep1Pipeline, `Step 1 (Download)`);
      
    } catch (e) {
      const errorMsg = e.response
        ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}`
        : e.message;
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
      
      // Check if job ID selection is required and provided
      if (availableStep1JobIds.length > 0 && !selectedStep1JobId) {
        setMessage({ type: 'error', text: 'Please select a Step 1 job ID to proceed' });
        setStep2Loading(false);
        return;
      }
      
      const apiUrl = API_BASE_URL || '';
      const years = parseCsvInts(pipelineRequest.years) || [2024];
      const rs_year = years[0];
      const collections = Array.isArray(pipelineRequest.collection)
        ? (pipelineRequest.collection.length > 0 ? pipelineRequest.collection : ['s1'])
        : [pipelineRequest.collection || 's1'];
      const months = (Array.isArray(pipelineRequest.months) && pipelineRequest.months.length)
        ? pipelineRequest.months
        : Array.from({ length: 12 }, (_, i) => i + 1);
      
      const body = {
        name: "step2_rs_preprocessing",
        steps: [
          {
            name: "rs_preprocessing",
            type: "rs_preprocessing",
            config: {
              aoi: pipelineRequest.aoi && pipelineRequest.aoi.length > 0 ? pipelineRequest.aoi : null,
              collection: collections.length === 1 ? collections[0] : collections,
              years: years,
              months: months,
              workdir: "data",
              year: rs_year,
              sensor: pipelineRequest.sensor || 'sentinel30',
              frequency: Number(pipelineRequest.frequency || 30),
              overlap: false,
              index: pipelineRequest.index || 'NDVI',
              steps: ["mosaic", "indices", "merge", "count_valid"],
              outdir: "merged_L30_S30",
              // Add reference to Step 1 job ID (if selected)
              ...(selectedStep1JobId && {
                step1_job_id: selectedStep1JobId.startsWith('pipeline_') 
                  ? selectedStep1JobId.replace('pipeline_', '')
                  : selectedStep1JobId
              }),
            }
          }
        ]
      };
      
      const resp = await axios.post(`${apiUrl}/api/pipelines`, body, { timeout: 60000 });
      setStep2Pipeline(resp.data);
      setMessage({ type: 'success', text: `Step 2 (RS Preprocessing) started (Pipeline ID: ${resp.data?.id})` });
      
      // Poll for completion
      pollPipelineStatus(resp.data?.id, setStep2Pipeline, 'Step 2 (RS Preprocessing)');
      
    } catch (e) {
      const errorMsg = e.response
        ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}`
        : e.message;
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
      
      // Check if job ID selection is required and provided
      if (availableStep2JobIds.length > 0 && !selectedStep2JobId) {
        setMessage({ type: 'error', text: 'Please select a Step 2 job ID to proceed' });
        setStep3Loading(false);
        return;
      }
      
      const apiUrl = API_BASE_URL || '';
      const aoi = pipelineRequest.aoi && pipelineRequest.aoi.length > 0 
        ? (Array.isArray(pipelineRequest.aoi) ? pipelineRequest.aoi[0] : pipelineRequest.aoi)
        : 'Tabanan';
      
      const inference_steps = [
        {"name": "timeseries", "type": "timeseries", "config": {"index": 0, "aoi": aoi}},
        {"name": "inference", "type": "inference", "config": {"index": 0, "aoi": aoi}},
        {"name": "merge", "type": "merge", "config": {"args": []}},
      ];
      
      const body = {
        name: "step3_rice_inference",
        steps: [
          {
            name: "rice_inference",
            type: "rice_inference",
            config: {
              steps: inference_steps,
              env: {},
              // Add reference to Step 2 job ID (if selected)
              ...(selectedStep2JobId && {
                step2_job_id: selectedStep2JobId.startsWith('pipeline_') 
                  ? selectedStep2JobId.replace('pipeline_', '')
                  : selectedStep2JobId
              }),
            }
          }
        ]
      };
      
      const resp = await axios.post(`${apiUrl}/api/pipelines`, body, { timeout: 60000 });
      setStep3Pipeline(resp.data);
      setMessage({ type: 'success', text: `Step 3 (Rice Inference) started (Pipeline ID: ${resp.data?.id})` });
      
      // Poll for completion
      pollPipelineStatus(resp.data?.id, setStep3Pipeline, 'Step 3 (Rice Inference)');
      
    } catch (e) {
      const errorMsg = e.response
        ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}`
        : e.message;
      setMessage({ type: 'error', text: `Failed to start Step 3: ${errorMsg}` });
      console.error('runStep3 error:', e);
    } finally {
      setStep3Loading(false);
    }
  };

  const publishToGeoServer = async () => {
    try {
      setGeoserverPublishing(true);
      setMessage({ type: '', text: '' });
      
      const apiUrl = API_BASE_URL || '';
      
      // Get GeoServer URL from config
      // Use public URL for UI links (browser), internal URL is used by backend for REST calls.
      const geoserverUrl =
        variables.GEOSERVER_PUBLIC_URL ||
        variables.GEOSERVER_URL ||
        'http://localhost:8080/geoserver';
      const workspace = variables.GEOSERVER_WORKSPACE || 'rice_monitoring';
      
      // Create a pipeline step to publish to GeoServer
      const body = {
        name: "publish_to_geoserver",
        steps: [
          {
            name: "geoserver_publish",
            type: "geoserver_publish",
            config: {
              input_dir: "results/inference",
              output_format: "vector",
              output_dir: "results/inference/vectors",
              class_value: 1,
              pattern: "*_class_xgb.tif"
            }
          }
        ]
      };
      
      const resp = await axios.post(`${apiUrl}/api/pipelines`, body, { timeout: 60000 });
      
      // Construct GeoServer URLs
      const baseUrl = geoserverUrl.replace(/\/$/, '');
      const wmsUrl = `${baseUrl}/${workspace}/wms`;
      const wfsUrl = `${baseUrl}/${workspace}/wfs`;
      const restUrl = `${baseUrl}/rest/layers/${workspace}`;
      
      setGeoserverUrl({
        base: baseUrl,
        workspace: workspace,
        wms: wmsUrl,
        wfs: wfsUrl,
        rest: restUrl
      });
      
      setMessage({ 
        type: 'success', 
        text: `GeoServer publishing started (Pipeline ID: ${resp.data?.id}). Layers will be available at the URLs below once processing completes.` 
      });
      
      // Poll for completion
      const pipelineId = resp.data?.id;
      if (pipelineId) {
        const pollInterval = setInterval(async () => {
          try {
            const statusResp = await axios.get(`${apiUrl}/api/pipelines/${pipelineId}`, { timeout: 15000 });
            const status = statusResp.data?.status;
            
            if (status === 'completed') {
              clearInterval(pollInterval);
              setMessage({ 
                type: 'success', 
                text: 'GeoServer publishing completed! Layers are now available.' 
              });
              
              // Try to get list of published layers
              try {
                // This would require a new API endpoint to list GeoServer layers
                // For now, we'll just show the base URLs
              } catch (e) {
                console.error('Failed to fetch layer list:', e);
              }
            } else if (status === 'failed') {
              clearInterval(pollInterval);
              setMessage({ 
                type: 'error', 
                text: `GeoServer publishing failed: ${statusResp.data?.error_message || 'Unknown error'}` 
              });
            }
          } catch (e) {
            console.error('Error polling pipeline status:', e);
          }
        }, 5000);
        
        // Clear interval after 5 minutes
        setTimeout(() => clearInterval(pollInterval), 300000);
      }
      
    } catch (e) {
      const errorMsg = e.response
        ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}`
        : e.message;
      setMessage({ type: 'error', text: `Failed to publish to GeoServer: ${errorMsg}` });
      console.error('publishToGeoServer error:', e);
    } finally {
      setGeoserverPublishing(false);
    }
  };

  const formatLogEntry = (logEntry) => {
    const ts = logEntry?.timestamp ? new Date(logEntry.timestamp).toLocaleString() : '';
    const level = logEntry?.level || 'INFO';
    return {
      timestamp: ts,
      level,
      module: logEntry?.module || '',
      message: logEntry?.message || '',
      exception: logEntry?.exception || '',
      raw: logEntry
    };
  };

  const fetchJobLogs = async (jobId) => {
    try {
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.get(`${apiUrl}/api/jobs/${jobId}/logs`, {
        timeout: 15000,
        params: { limit: 500 }
      });
      const logs = Array.isArray(resp.data) ? resp.data : [];
      // API returns newest-first; store oldest-first for reading
      const formatted = logs.slice().reverse().map(formatLogEntry);
      setPipelineLogs(prev => ({ ...prev, [jobId]: formatted }));
    } catch (e) {
      console.error(`Failed to load logs for job ${jobId}:`, e);
    }
  };

  const startMasterPipeline = async () => {
    try {
      setPipelineLoading(true);
      setMessage({ type: '', text: '' });

      const apiUrl = API_BASE_URL || '';
      const body = {
        include_training: !!pipelineRequest.include_training,
        aoi: pipelineRequest.aoi && pipelineRequest.aoi.length > 0 ? pipelineRequest.aoi : null,
        years: parseCsvInts(pipelineRequest.years),
        months: (Array.isArray(pipelineRequest.months) && pipelineRequest.months.length) ? pipelineRequest.months : null,
        sentinel_option: pipelineRequest.sentinel_option || 'fetch',
        sensor: pipelineRequest.sensor || 'sentinel30',
        frequency: Number(pipelineRequest.frequency || 30),
        index: pipelineRequest.index || 'NDVI',
        collection: Array.isArray(pipelineRequest.collection) 
          ? (pipelineRequest.collection.length > 0 ? pipelineRequest.collection : ['s1'])
          : [pipelineRequest.collection || 's1'],
      };

      const resp = await axios.post(`${apiUrl}/api/pipelines/master`, body, { timeout: 30000 });
      setPipeline(resp.data);
      setPipelineId(resp.data?.id ?? null);
      setPipelineLogs({});
      setMessage({ type: 'success', text: `Started master pipeline (ID: ${resp.data?.id}). Steps run sequentially: 1 → 2 → 3 → 4.` });
    } catch (e) {
      const errorMsg = e.response
        ? `Server error: ${e.response.status} - ${e.response.data?.detail || e.message}`
        : e.code === 'ECONNABORTED'
        ? 'Request timeout. The API may be busy starting the pipeline.'
        : `Network error: ${e.message}`;
      setMessage({ type: 'error', text: `Failed to start master pipeline: ${errorMsg}` });
      console.error('startMasterPipeline error:', e);
    } finally {
      setPipelineLoading(false);
    }
  };

  // Poll pipeline status when a pipeline is active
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

        // If we know the current step job_id, stream its logs
        const stepName = steps[currentStep]?.name;
        const jobId = stepName && results[stepName]?.job_id ? results[stepName].job_id : null;
        if (jobId) {
          fetchJobLogs(jobId);
        }

        if (status === 'completed' || status === 'failed' || status === 'cancelled') {
          // Load logs for all jobs once done and refresh outputs
          const jobIds = Object.values(results)
            .map(v => v?.job_id)
            .filter(Boolean);
          for (const jid of jobIds) {
            fetchJobLogs(jid);
          }
          loadInferenceOutputs();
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
  }, [pipelineId]);

  // Auto-scroll formatted log panels to bottom when new logs arrive
  useEffect(() => {
    const nodes = document.querySelectorAll('.pipeline-logs-content');
    nodes.forEach((n) => {
      n.scrollTop = n.scrollHeight;
    });
  }, [pipelineLogs]);

  // Load outputs once at startup (best-effort)
  useEffect(() => {
    loadInferenceOutputs();
  }, []);

  // Categorize all variables
  const allKeys = Object.keys(editing).sort();
  const categorized = {};
  
  Object.keys(groupedVariables).forEach(category => {
    categorized[category] = allKeys.filter(key => 
      groupedVariables[category].includes(key)
    );
  });
  
  // Add uncategorized variables to "Other"
  const categorizedKeys = Object.values(categorized).flat();
  categorized['Other'] = allKeys.filter(key => !categorizedKeys.includes(key));

  const pipelineSummary = useMemo(() => {
    if (!pipeline) return null;
    const status = pipeline.status || '';
    const results = pipeline.results || {};
    const steps = Array.isArray(pipeline.steps) ? pipeline.steps : [];
    const currentStep = Number.isFinite(pipeline.current_step) ? pipeline.current_step : 0;
    const currentName = steps[currentStep]?.name || null;
    
    // Check if rice_inference step is completed
    const riceInferenceStep = steps.find(s => s.name === 'rice_inference' || s.type === 'rice_inference');
    const riceInferenceResult = riceInferenceStep ? results[riceInferenceStep.name] : null;
    const riceInferenceCompleted = riceInferenceResult?.status === 'completed';
    
    return { status, results, steps, currentStep, currentName, riceInferenceCompleted };
  }, [pipeline]);

  // Check individual step completion status
  const step1Completed = step1Pipeline?.status === 'completed';
  const step2Completed = step2Pipeline?.status === 'completed';
  const step3Completed = step3Pipeline?.status === 'completed';
  
  // Check if any step is currently running
  const isAnyStepRunning = 
    step1Pipeline?.status?.toLowerCase() === 'running' ||
    step2Pipeline?.status?.toLowerCase() === 'running' ||
    step3Pipeline?.status?.toLowerCase() === 'running' ||
    pipeline?.status?.toLowerCase() === 'running' ||
    geoserverPublishing ||
    step1Loading ||
    step2Loading ||
    step3Loading ||
    pipelineLoading;
  
  // Check if inference outputs exist (best-effort; allows enabling buttons even if pipelines aren't tracked)
  const hasInferenceOutputs =
    inferenceOutputs?.exists && Array.isArray(inferenceOutputs?.items) && inferenceOutputs.items.length > 0;

  // GeoServer publish expects classification GeoTIFF(s) matching "*_class_xgb.tif" under results/inference.
  // Tighten enablement so the button only becomes active when a publishable file exists.
  const hasPublishableInferenceTifs =
    inferenceOutputs?.exists &&
    Array.isArray(inferenceOutputs?.items) &&
    (inferenceOutputs.items || []).some((it) => !it?.is_dir && /_class_xgb\.tif$/i.test(it?.path || ""));
  
  // For sequential steps: step2 requires step1 OR outputs exist, step3 requires step2 OR outputs exist.
  // For publish: require step3 completion OR a publishable inference tif on disk.
  const step2Enabled = step1Completed || hasInferenceOutputs;
  const step3Enabled = step2Completed || hasInferenceOutputs;
  const geoserverEnabled = step3Completed || hasPublishableInferenceTifs;

  if (loading) {
    return (
      <div className="loading-container">
        <div className="spinner"></div>
        <p>Loading configuration...</p>
      </div>
    );
  }

  return (
    <div className="config-manager">
      <div className="config-header">
        <h2>Environment Variables</h2>
        <div className="config-actions">
          <button onClick={handleAddNew} className="btn btn-secondary">
            + Add Variable
          </button>
          <button onClick={handleReset} className="btn btn-secondary">
            Reset
          </button>
          <button 
            onClick={handleSave} 
            className="btn btn-primary"
            disabled={saving}
          >
            {saving ? 'Saving...' : 'Save Configuration'}
          </button>
        </div>
      </div>

      {message.text && (
        <div className={`message message-${message.type}`}>
          {message.text}
        </div>
      )}

      <div className="config-wrapper">
        {/* Navigation Sidebar */}
        <nav className="config-nav">
          <div className="nav-header">
            <h3>Quick Navigation</h3>
            <button 
              className="nav-toggle"
              onClick={() => setShowMobileNav(!showMobileNav)}
              aria-label="Toggle navigation"
            >
              <span className={showMobileNav ? 'open' : ''}>☰</span>
            </button>
          </div>
          <ul className={`nav-list ${showMobileNav ? 'mobile-open' : ''}`}>
            <li key="Master Pipeline">
              <button
                className={`nav-item ${activeGroup === 'Master Pipeline' ? 'active' : ''}`}
                onClick={() => scrollToGroup('Master Pipeline')}
              >
                <span className="nav-item-name">Scheduled Pipeline</span>
                <span className="nav-item-count">Auto</span>
              </button>
            </li>
            {Object.keys(categorized).map(category => {
              const keys = categorized[category];
              if (keys.length === 0) return null;
              const count = keys.length;
              return (
                <li key={category}>
                  <button
                    className={`nav-item ${activeGroup === category ? 'active' : ''}`}
                    onClick={() => scrollToGroup(category)}
                  >
                    <span className="nav-item-name">{category}</span>
                    <span className="nav-item-count">{count}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </nav>

        {/* Main Content */}
        <div className="config-content">
          {/* Master Pipeline Panel */}
          <div
            id={getGroupId('Master Pipeline')}
            className="config-group pipeline-group"
          >
            <h3 className="group-title">
              Scheduled Pipeline (All Steps)
              <span className="group-count">(download → preprocess → ML → publish)</span>
            </h3>

              <div className="pipeline-status">
                <div className="pipeline-status-row">
                  <div className="pipeline-status-section">
                    <div className="pipeline-status-title">Active Pipelines</div>
                    {pipelineId && (
                      <div className="pipeline-status-item">
                        <strong>Master Pipeline</strong>: ID {pipelineId} - 
                        <span className={`status-badge status-${(pipelineSummary?.status || 'pending').toLowerCase()}`}>
                          {pipelineSummary?.status || 'pending'}
                        </span>
                      </div>
                    )}
                    {step1Pipeline?.id && (
                      <div className="pipeline-status-item">
                        <strong>Step 1 (Sentinel Download)</strong>: ID {step1Pipeline.id} - 
                        <span className={`status-badge status-${(step1Pipeline.status || 'pending').toLowerCase()}`}>
                          {step1Pipeline.status || 'pending'}
                        </span>
                      </div>
                    )}
                    {step2Pipeline?.id && (
                      <div className="pipeline-status-item">
                        <strong>Step 2 (RS Preprocessing)</strong>: ID {step2Pipeline.id} - 
                        <span className={`status-badge status-${(step2Pipeline.status || 'pending').toLowerCase()}`}>
                          {step2Pipeline.status || 'pending'}
                        </span>
                      </div>
                    )}
                    {step3Pipeline?.id && (
                      <div className="pipeline-status-item">
                        <strong>Step 3 (Rice Inference)</strong>: ID {step3Pipeline.id} - 
                        <span className={`status-badge status-${(step3Pipeline.status || 'pending').toLowerCase()}`}>
                          {step3Pipeline.status || 'pending'}
                        </span>
                      </div>
                    )}
                    {!pipelineId && !step1Pipeline?.id && !step2Pipeline?.id && !step3Pipeline?.id && (
                      <div className="pipeline-status-item pipeline-hint">
                        No active pipelines. Start a pipeline to see status here.
                      </div>
                    )}
                  </div>
                </div>
              </div>

              {/* Pipeline hint and outputs moved below pipeline-status */}
              {!pipelineSummary?.steps?.length && (
                <div className="pipeline-hint">
                  Start a pipeline to see step status and logs here.
                </div>
              )}

              <div className="pipeline-outputs">
                <div className="pipeline-subtitle">Inference outputs</div>
                <div 
                  className="pipeline-output-path"
                  onClick={() => setIsOutputsExpanded(!isOutputsExpanded)}
                  style={{ cursor: 'pointer', userSelect: 'none', position: 'relative', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem' }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem', flex: 1 }}>
                    <span style={{ fontSize: '0.9rem' }}>{isOutputsExpanded ? '▼' : '▶'}</span>
                    <strong>Path:</strong> {inferenceOutputs?.base_dir || '-'}
                    {inferenceOutputs?.exists && (
                      <span style={{ fontSize: '0.85rem', color: '#666' }}>
                        ({inferenceOutputs.items?.length || 0} items)
                      </span>
                    )}
                  </div>
                  {inferenceOutputs?.exists && (
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        deleteInferenceOutputs();
                      }}
                      className="btn btn-secondary pipeline-output-delete-btn"
                      disabled={deletingOutputs}
                      title="Delete all files in inference outputs directory"
                    >
                      {deletingOutputs ? 'Deleting...' : '🗑️ Delete All'}
                    </button>
                  )}
                  {isOutputsExpanded && inferenceOutputs?.exists && (
                    <ul className="pipeline-outputs-list" style={{ marginTop: '0.75rem' }}>
                      {(inferenceOutputs.items || []).slice(0, 200).map((it) => {
                        const isExpanded = expandedOutputItems.has(it.path);
                        return (
                          <li key={it.path} className="pipeline-output-item">
                            <div 
                              className="pipeline-output-header"
                              onClick={(e) => {
                                e.stopPropagation(); // Prevent triggering parent toggle
                                const newExpanded = new Set(expandedOutputItems);
                                if (isExpanded) {
                                  newExpanded.delete(it.path);
                                } else {
                                  newExpanded.add(it.path);
                                }
                                setExpandedOutputItems(newExpanded);
                              }}
                              style={{ cursor: 'pointer', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem' }}
                            >
                              <span className="pipeline-output-name">
                                <span style={{ marginRight: '0.5rem', fontSize: '0.8rem' }}>{isExpanded ? '▼' : '▶'}</span>
                                {it.is_dir ? 'DIR' : 'FILE'}: {it.path}
                              </span>
                              {!it.is_dir && (
                                <span className="pipeline-output-size">{Math.round((it.size_bytes || 0) / 1024)} KB</span>
                              )}
                            </div>
                            {isExpanded && (
                              <div className="pipeline-output-details" style={{ marginTop: '0.5rem', paddingLeft: '1.5rem', fontSize: '0.85rem', color: '#666' }}>
                                {it.is_dir ? 'Directory contents' : `File size: ${Math.round((it.size_bytes || 0) / 1024)} KB`}
                              </div>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  )}
                  {isOutputsExpanded && !inferenceOutputs?.exists && (
                    <div className="pipeline-hint" style={{ marginTop: '0.75rem' }}>No inference outputs found yet.</div>
                  )}
                </div>
              </div>

            <div className="pipeline-panel">
              <div className="pipeline-controls">
                <div className="pipeline-control-row">
                  <label className="pipeline-label">AOI (Area of Interest)</label>
                  <Select
                    isMulti
                    isDisabled={districtsLoading}
                    isLoading={districtsLoading}
                    options={districts.map(district => ({ value: district, label: district }))}
                    value={(pipelineRequest.aoi || []).map(aoi => ({ value: aoi, label: aoi }))}
                    onChange={(selected) => {
                      const values = selected ? selected.map(option => option.value) : [];
                      setPipelineRequest(prev => ({ ...prev, aoi: values }));

                      // Apply immediately: update runtime config via API (stored server-side).
                      const aoiSlug = slugifyAoiNames(values);
                      autoSaveConfigUpdates(
                        {
                          // Keep these runtime-managed keys in the backend store (Postgres config_vars)
                          BALI_AOI_NAMES: values.join(', '),
                          AOI_SLUG: aoiSlug,
                        },
                        `AOI updated: ${values.join(', ')} (AOI_SLUG=${aoiSlug})`
                      );
                    }}
                    placeholder={districtsLoading ? "Loading districts..." : districts.length === 0 ? "No districts found" : "Select districts..."}
                    className="pipeline-input"
                    classNamePrefix="select"
                    styles={{
                      control: (base) => ({
                        ...base,
                        minHeight: '38px',
                      }),
                      menu: (base) => ({
                        ...base,
                        zIndex: 9999,
                      }),
                    }}
                  />
                </div>
                <div className="pipeline-control-row">
                  <label className="pipeline-label">Collection</label>
                  <Select
                    isMulti
                    value={Array.isArray(pipelineRequest.collection) 
                      ? pipelineRequest.collection.map(c => ({
                          value: c,
                          label: c === 's1' ? 'Sentinel-1 (S1)' :
                                 c === 's2' ? 'Sentinel-2 (S2)' :
                                 c === 'HLSS30' ? 'HLS Sentinel-30 (HLSS30)' :
                                 c === 'HLSL30' ? 'HLS Landsat-30 (HLSL30)' :
                                 c === 'ECO_L2T_STARS' ? 'ECOSTRESS (ECO_L2T_STARS)' :
                                 c
                        }))
                      : [{ value: pipelineRequest.collection || 's1', label: 'Sentinel-1 (S1)' }]
                    }
                    onChange={(selectedOptions) => {
                      const values = selectedOptions ? selectedOptions.map(opt => opt.value) : ['s1'];
                      setPipelineRequest(prev => ({ ...prev, collection: values }));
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
                      control: (base) => ({
                        ...base,
                        minHeight: '38px',
                      }),
                      menu: (base) => ({
                        ...base,
                        zIndex: 9999,
                      }),
                    }}
                  />
                  {Array.isArray(pipelineRequest.collection) && 
                   pipelineRequest.collection.some(c => ['HLSS30', 'HLSL30', 'ECO_L2T_STARS'].includes(c?.toUpperCase())) && (
                    <div style={{ fontSize: '0.85em', color: '#666', marginTop: '4px' }}>
                      HLS collections use TIME_BOUNDS (derived from Years/Months if not specified)
                    </div>
                  )}
                </div>
                <div className="pipeline-control-row">
                  <label className="pipeline-label">Years</label>
                  <Select
                    value={(() => {
                      const yearsArray = parseCsvInts(pipelineRequest.years) || [];
                      const currentYear = new Date().getFullYear();
                      const firstYear = yearsArray.find(y => y >= 2017 && y <= currentYear);
                      return firstYear ? { value: String(firstYear), label: String(firstYear) } : null;
                    })()}
                    onChange={(selectedOption) => {
                      const yearValue = selectedOption ? selectedOption.value : '';
                      setPipelineRequest(prev => ({ ...prev, years: yearValue }));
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
                      control: (base) => ({
                        ...base,
                        minHeight: '38px',
                      }),
                      menu: (base) => ({
                        ...base,
                        zIndex: 9999,
                      }),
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
                      return months
                        .map(m => monthOptions.find(opt => opt.value === m))
                        .filter(Boolean);
                    })()}
                    onChange={(selectedOptions) => {
                      const values = selectedOptions ? selectedOptions.map(opt => opt.value) : [];
                      if (values.includes('__ALL_MONTHS__')) {
                        setPipelineRequest(prev => ({ ...prev, months: allMonthsValue }));
                        return;
                      }
                      // Keep only numeric month values (1..12)
                      const monthNums = values
                        .map(v => (typeof v === 'number' ? v : parseInt(String(v), 10)))
                        .filter(n => Number.isFinite(n) && n >= 1 && n <= 12);
                      setPipelineRequest(prev => ({ ...prev, months: monthNums }));
                    }}
                    options={monthsSelectOptions}
                    className="pipeline-input"
                    classNamePrefix="select"
                    placeholder="Select months (optional)"
                    isClearable
                    styles={{
                      control: (base) => ({
                        ...base,
                        minHeight: '38px',
                      }),
                      menu: (base) => ({
                        ...base,
                        zIndex: 9999,
                      }),
                    }}
                  />
                </div>
                <div className="pipeline-control-row">
                  <label className="pipeline-label">Sentinel Option</label>
                  <Select
                    value={{ value: pipelineRequest.sentinel_option, label: pipelineRequest.sentinel_option }}
                    onChange={(option) => setPipelineRequest(prev => ({ ...prev, sentinel_option: option.value }))}
                    options={[
                      { value: 'fetch', label: 'fetch' },
                      { value: 'metadata', label: 'metadata' },
                    ]}
                    className="pipeline-input"
                    classNamePrefix="select"
                    styles={{
                      control: (base) => ({
                        ...base,
                        minHeight: '38px',
                      }),
                      menu: (base) => ({
                        ...base,
                        zIndex: 9999,
                      }),
                    }}
                  />
                </div>
            
                <div className="pipeline-control-row">
                  <label className="pipeline-label">Frequency (days)</label>
                  <input
                    type="number"
                    className="pipeline-input"
                    value={pipelineRequest.frequency}
                    onChange={(e) => setPipelineRequest(prev => ({ ...prev, frequency: e.target.value }))}
                  />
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
                      onBlur={() => { if (!scheduleLocked) applyMasterSchedule(); }}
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
                    value={{ value: pipelineRequest.index, label: pipelineRequest.index }}
                    onChange={(option) => setPipelineRequest(prev => ({ ...prev, index: option.value }))}
                    options={[
                      { value: 'NDVI', label: 'NDVI' },
                      { value: 'LSWI', label: 'LSWI' },
                    ]}
                    className="pipeline-input"
                    classNamePrefix="select"
                    styles={{
                      control: (base) => ({
                        ...base,
                        minHeight: '38px',
                      }),
                      menu: (base) => ({
                        ...base,
                        zIndex: 9999,
                      }),
                    }}
                  />
                </div>
                <div className="pipeline-control-row pipeline-checkbox">
                  <label>
                    <input
                      type="checkbox"
                      checked={!!pipelineRequest.include_training}
                      onChange={(e) => setPipelineRequest(prev => ({ ...prev, include_training: e.target.checked }))}
                    />
                    Include training step (optional)
                  </label>
                </div>

                <div className="pipeline-actions">
                  <button
                    onClick={startMasterPipeline}
                    className="btn btn-primary"
                    disabled={pipelineLoading}
                  >
                    {pipelineLoading ? 'Starting...' : 'Run All Steps Now'}
                  </button>
                  <button
                    onClick={loadInferenceOutputs}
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
                            value={availableStep1JobIds.find(opt => opt.value === selectedStep1JobId) || null}
                            onChange={(option) => setSelectedStep1JobId(option ? option.value : null)}
                            options={availableStep1JobIds}
                            className="pipeline-input"
                            classNamePrefix="select"
                            placeholder="Select a Step 1 job ID"
                            isClearable
                            styles={{
                              control: (base) => ({
                                ...base,
                                minHeight: '32px',
                                fontSize: '0.9rem',
                              }),
                              menu: (base) => ({
                                ...base,
                                zIndex: 9999,
                              }),
                            }}
                          />
                        </div>
                      ) : step1Completed && (
                        <div style={{ fontSize: '0.85rem', color: '#666', marginBottom: '0.75rem', fontStyle: 'italic' }}>
                          No completed Step 1 jobs found. Click "Refresh Outputs" to load available job IDs.
                        </div>
                      )}
                      <button
                        onClick={runStep2}
                        className="btn btn-primary btn-step"
                        disabled={step2Loading || !step2Enabled || (availableStep1JobIds.length > 0 && !selectedStep1JobId)}
                        title={!step2Enabled ? 'Complete Step 1 first or refresh outputs' : (availableStep1JobIds.length > 0 && !selectedStep1JobId) ? 'Please select a Step 1 job ID' : step2Completed ? 'Click to re-run Step 2' : 'Run RS preprocessing'}
                        style={{
                          opacity: (step2Enabled && !step2Loading && (availableStep1JobIds.length === 0 || selectedStep1JobId)) ? 1 : 0.5,
                          cursor: (step2Enabled && !step2Loading && (availableStep1JobIds.length === 0 || selectedStep1JobId)) ? 'pointer' : 'not-allowed'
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
                            value={availableStep2JobIds.find(opt => opt.value === selectedStep2JobId) || null}
                            onChange={(option) => setSelectedStep2JobId(option ? option.value : null)}
                            options={availableStep2JobIds}
                            className="pipeline-input"
                            classNamePrefix="select"
                            placeholder="Select a Step 2 job ID"
                            isClearable
                            styles={{
                              control: (base) => ({
                                ...base,
                                minHeight: '32px',
                                fontSize: '0.9rem',
                              }),
                              menu: (base) => ({
                                ...base,
                                zIndex: 9999,
                              }),
                            }}
                          />
                        </div>
                      ) : step2Completed && (
                        <div style={{ fontSize: '0.85rem', color: '#666', marginBottom: '0.75rem', fontStyle: 'italic' }}>
                          No completed Step 2 jobs found. Click "Refresh Outputs" to load available job IDs.
                        </div>
                      )}
                      <button
                        onClick={runStep3}
                        className="btn btn-primary btn-step"
                        disabled={step3Loading || !step3Enabled || (availableStep2JobIds.length > 0 && !selectedStep2JobId)}
                        title={!step3Enabled ? 'Complete Step 2 first or refresh outputs' : (availableStep2JobIds.length > 0 && !selectedStep2JobId) ? 'Please select a Step 2 job ID' : step3Completed ? 'Click to re-run Step 3' : 'Run rice inference'}
                        style={{
                          opacity: (step3Enabled && !step3Loading && (availableStep2JobIds.length === 0 || selectedStep2JobId)) ? 1 : 0.5,
                          cursor: (step3Enabled && !step3Loading && (availableStep2JobIds.length === 0 || selectedStep2JobId)) ? 'pointer' : 'not-allowed'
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
                      <button
                        onClick={publishToGeoServer}
                        className="btn btn-primary btn-step"
                        disabled={geoserverPublishing || !geoserverEnabled}
                        title={
                          !geoserverEnabled
                              ? 'Complete Step 3 or ensure a *_class_xgb.tif exists in results/inference (then Refresh Outputs)'
                              : 'Publish inference results to GeoServer'
                        }
                        style={{
                          opacity: (geoserverEnabled && !geoserverPublishing) ? 1 : 0.5,
                          cursor: (geoserverEnabled && !geoserverPublishing) ? 'pointer' : 'not-allowed'
                        }}
                      >
                        {geoserverPublishing ? 'Publishing...' : 'Publish to GeoServer'}
                      </button>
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
                              <span className="pipeline-step-name">{idx + 1}. {s.name}</span>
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
                                          <span className={`log-level-badge log-level-${levelLower}`}>
                                            {log.level || 'INFO'}
                                          </span>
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

              {geoserverUrl && (
                <div className="pipeline-geoserver">
                  <div className="pipeline-subtitle">GeoServer REST Service URLs</div>
                  <div className="geoserver-urls">
                    <div className="geoserver-url-item">
                      <strong>Base URL:</strong>{' '}
                      <a href={geoserverUrl.base} target="_blank" rel="noopener noreferrer">
                        {geoserverUrl.base}
                      </a>
                    </div>
                    <div className="geoserver-url-item">
                      <strong>Workspace:</strong> {geoserverUrl.workspace}
                    </div>
                    <div className="geoserver-url-item">
                      <strong>WMS Service:</strong>{' '}
                      <a href={geoserverUrl.wms} target="_blank" rel="noopener noreferrer">
                        {geoserverUrl.wms}
                      </a>
                    </div>
                    <div className="geoserver-url-item">
                      <strong>WFS Service:</strong>{' '}
                      <a href={geoserverUrl.wfs} target="_blank" rel="noopener noreferrer">
                        {geoserverUrl.wfs}
                      </a>
                    </div>
                    <div className="geoserver-url-item">
                      <strong>REST API:</strong>{' '}
                      <a href={geoserverUrl.rest} target="_blank" rel="noopener noreferrer">
                        {geoserverUrl.rest}
                      </a>
                    </div>
                    <div className="geoserver-url-hint">
                      <small>
                        Example layer URL: {geoserverUrl.base}/{geoserverUrl.workspace}/wms?service=WMS&version=1.1.0&request=GetMap&layers={geoserverUrl.workspace}:Gianyar&...
                      </small>
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>

          {Object.keys(categorized).map(category => {
            const keys = categorized[category];
            if (keys.length === 0) return null;

            return (
              <div 
                key={category} 
                id={getGroupId(category)}
                className="config-group"
              >
                <h3 className="group-title">
                  {category}
                  <span className="group-count">({keys.length})</span>
                </h3>
                <div className="variables-list">
                  {keys.map(key => {
                    const info = getVariableInfo(key);
                    const value = editing[key] || '';
                    const isSensitive = info.sensitive;
                    
                    return (
                      <div key={key} className="variable-item">
                        <div className="variable-header">
                          <label className="variable-label">
                            {key}
                            {info.required && <span className="required">*</span>}
                          </label>
                          <button
                            onClick={() => handleDelete(key)}
                            className="btn-delete"
                            title="Delete variable"
                          >
                            ×
                          </button>
                        </div>
                        {info.description && (
                          <div className="variable-description">{info.description}</div>
                        )}
                        <div className="variable-input-group">
                          <input
                            type={isSensitive ? "password" : "text"}
                            className="variable-input"
                            value={value}
                            onChange={(e) => handleChange(key, e.target.value)}
                            placeholder={info.default || `Enter ${key.toLowerCase().replace(/_/g, ' ')}`}
                          />
                          <span className="variable-type">{info.type}</span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Back to Top Button */}
      <button 
        className="back-to-top"
        onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })}
        aria-label="Back to top"
      >
        ↑
      </button>

      <div className="config-footer">
        <p className="help-text">
          Changes are saved to the .env file. Some services may need to be restarted for changes to take effect.
        </p>
      </div>
    </div>
  );
};

export default ConfigManager;

