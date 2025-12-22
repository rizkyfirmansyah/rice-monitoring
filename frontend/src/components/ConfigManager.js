import React, { useState, useEffect, useMemo } from 'react';
import axios from 'axios';
import './ConfigManager.css';

// Use relative URL in development (proxy) or absolute URL in production
const API_BASE_URL = process.env.REACT_APP_API_URL || 
  (process.env.NODE_ENV === 'production' ? '' : 'http://localhost:8000');

// Define groupedVariables outside component so it's accessible in useEffect
const groupedVariables = {
  'Database': [
    'DATABASE_URL', 'POSTGRES_USER', 'POSTGRES_PASSWORD', 'POSTGRES_DB', 'POSTGRES_PORT'
  ],
  'Paths & Directories': [
    'WORKDIR_SENTINEL', 'WORKDIR', 'BALI_BASE_DIR', 'BALI_BASE_DIR',
    'GEOSTACK_PATH', 'BASE_ENV_FILE'
  ],
  'Bali Configuration': [
    'BALI_TEMPLATE', 'BALI_SUBPROV_SHP', 'BALI_SUBPROV_FIELD',
    'BALI_AOI_NAMES', 'BALI_PIXEL_DATASET', 'BALI_ID_SLICE_DIR',
    'BALI_TS_SHARDS_DIR', 'BALI_INFER_DIR', 'BALI_CACHE_DIR',
    'BALI_DEM_4326_PATH', 'BALI_DEM_TEMPLATE_TIF', 'BALI_NDVI_TIF_PATH',
    'BALI_LSWI_TIF_PATH', 'BALI_NDVI_TEMPLATE_TIF', 'BALI_DISTRICT_SHP',
    'BALI_DISTRICT_FIELD', 'BALI_DISTRICT_SHP_IND3', 'BALI_DISTRICT_FIELD_IND3',
    'BALI_DIST_FRAC_JSON', 'BALI_DIST_FRAC_JSON_IND3', 'BALI_LABEL_SEASON1_TIF',
    'BALI_LABEL_SEASON2_TIF', 'BALI_INFER_NDVI_TIF', 'BALI_INFER_NDVI_PARQUET',
    'BALI_INFER_LSWI_PARQUET', 'BALI_INFER_DEM_PARQUET', 'BALI_IN_PARQUET',
    'BALI_JOB_DIR_COL', 'BALI_JOB_FILE_COL', 'BALI_ERODE_PIXELS', 'BALI_KEEP_DIRECTION'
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
    'GEOSERVER_URL', 'GEOSERVER_USERNAME', 'GEOSERVER_PASSWORD',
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
    months: '',
    sentinel_option: 'fetch',
    sensor: 'sentinel30',
    frequency: 30,
    index: 'NDVI'
  });
  const [pipelineId, setPipelineId] = useState(null);
  const [pipeline, setPipeline] = useState(null);
  const [pipelineLoading, setPipelineLoading] = useState(false);
  const [pipelineLogs, setPipelineLogs] = useState({}); // jobId -> text
  const [inferenceOutputs, setInferenceOutputs] = useState({ exists: false, base_dir: '', items: [] });
  const [districts, setDistricts] = useState([]);
  const [districtsLoading, setDistrictsLoading] = useState(false);
  const [geoserverPublishing, setGeoserverPublishing] = useState(false);
  const [geoserverUrl, setGeoserverUrl] = useState(null);
  const [geoserverLayers, setGeoserverLayers] = useState([]);
  
  // Individual step pipelines
  const [step1Pipeline, setStep1Pipeline] = useState(null);
  const [step2Pipeline, setStep2Pipeline] = useState(null);
  const [step3Pipeline, setStep3Pipeline] = useState(null);
  const [step1Loading, setStep1Loading] = useState(false);
  const [step2Loading, setStep2Loading] = useState(false);
  const [step3Loading, setStep3Loading] = useState(false);

  useEffect(() => {
    loadConfig();
    loadSchema();
    loadDistricts();
  }, []);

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
      setEditing(response.data.variables || {});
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

  const loadInferenceOutputs = async () => {
    try {
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.get(`${apiUrl}/api/results/inference`, { timeout: 15000 });
      setInferenceOutputs(resp.data || { exists: false, base_dir: '', items: [] });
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
      const years = parseCsvInts(pipelineRequest.years) || [2024];
      const months = parseCsvInts(pipelineRequest.months) || Array.from({length: 12}, (_, i) => i + 1);
      
      const body = {
        name: "step1_sentinel_download",
        steps: [
          {
            name: "sentinel_download",
            type: "sentinel_download",
            config: {
              workdir: "sentinel_downloads",
              bounds: defaultBounds,
              years: years,
              months: months,
              collection: "s1",
              search_method: "intersect",
              overlap: 25.0,
              option: pipelineRequest.sentinel_option || 'fetch',
            }
          }
        ]
      };
      
      const resp = await axios.post(`${apiUrl}/api/pipelines`, body, { timeout: 60000 });
      setStep1Pipeline(resp.data);
      setMessage({ type: 'success', text: `Step 1 (Sentinel Download) started (Pipeline ID: ${resp.data?.id})` });
      
      // Poll for completion
      pollPipelineStatus(resp.data?.id, setStep1Pipeline, 'Step 1 (Sentinel Download)');
      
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
      
      const apiUrl = API_BASE_URL || '';
      const years = parseCsvInts(pipelineRequest.years) || [2024];
      const rs_year = years[0];
      
      const body = {
        name: "step2_rs_preprocessing",
        steps: [
          {
            name: "rs_preprocessing",
            type: "rs_preprocessing",
            config: {
              workdir: "data",
              year: rs_year,
              sensor: pipelineRequest.sensor || 'sentinel30',
              frequency: Number(pipelineRequest.frequency || 30),
              overlap: false,
              index: pipelineRequest.index || 'NDVI',
              steps: ["mosaic", "indices", "merge", "count_valid"],
              outdir: "merged_L30_S30",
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
              env: {}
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
      const geoserverUrl = variables.GEOSERVER_URL || 'http://geoserver:8080/geoserver';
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

  const fetchJobLogs = async (jobId) => {
    try {
      const apiUrl = API_BASE_URL || '';
      const resp = await axios.get(`${apiUrl}/api/jobs/${jobId}/logs`, {
        timeout: 15000,
        params: { limit: 200 }
      });
      const logs = Array.isArray(resp.data) ? resp.data : [];
      // API returns newest-first; display oldest-first
      const text = logs
        .slice()
        .reverse()
        .map(l => `${l.timestamp} [${l.level}] ${l.module ? `${l.module}: ` : ''}${l.message}`)
        .join('\n');
      setPipelineLogs(prev => ({ ...prev, [jobId]: text }));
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
        months: parseCsvInts(pipelineRequest.months),
        sentinel_option: pipelineRequest.sentinel_option || 'fetch',
        sensor: pipelineRequest.sensor || 'sentinel30',
        frequency: Number(pipelineRequest.frequency || 30),
        index: pipelineRequest.index || 'NDVI',
      };

      const resp = await axios.post(`${apiUrl}/api/pipelines/master`, body, { timeout: 30000 });
      setPipeline(resp.data);
      setPipelineId(resp.data?.id ?? null);
      setPipelineLogs({});
      setMessage({ type: 'success', text: `Started master pipeline (ID: ${resp.data?.id})` });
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
  
  // For sequential steps: step2 requires step1, step3 requires step2, geoserver requires step3
  const step2Enabled = step1Completed;
  const step3Enabled = step2Completed;
  const geoserverEnabled = step3Completed;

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
                <span className="nav-item-name">Master Pipeline</span>
                <span className="nav-item-count">Run</span>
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
              Master Pipeline
              <span className="group-count">(download → preprocess → ML)</span>
            </h3>

            <div className="pipeline-panel">
              <div className="pipeline-controls">
                <div className="pipeline-control-row">
                  <label className="pipeline-label">AOI (Area of Interest)</label>
                  <select
                    className="pipeline-input"
                    multiple
                    size={Math.min(districts.length, 8)}
                    value={pipelineRequest.aoi || []}
                    onChange={(e) => {
                      const selected = Array.from(e.target.selectedOptions, option => option.value);
                      setPipelineRequest(prev => ({ ...prev, aoi: selected }));
                    }}
                    disabled={districtsLoading}
                    style={{ minHeight: '120px', padding: '8px' }}
                  >
                    {districtsLoading ? (
                      <option>Loading districts...</option>
                    ) : districts.length === 0 ? (
                      <option>No districts found</option>
                    ) : (
                      districts.map(district => (
                        <option key={district} value={district}>
                          {district}
                        </option>
                      ))
                    )}
                  </select>
                  {pipelineRequest.aoi && pipelineRequest.aoi.length > 0 && (
                    <div style={{ fontSize: '0.85em', color: '#666', marginTop: '4px' }}>
                      Selected: {pipelineRequest.aoi.join(', ')}
                    </div>
                  )}
                </div>
                <div className="pipeline-control-row">
                  <label className="pipeline-label">Years</label>
                  <input
                    className="pipeline-input"
                    value={pipelineRequest.years}
                    placeholder="e.g. 2024,2025 (optional)"
                    onChange={(e) => setPipelineRequest(prev => ({ ...prev, years: e.target.value }))}
                  />
                </div>
                <div className="pipeline-control-row">
                  <label className="pipeline-label">Months</label>
                  <input
                    className="pipeline-input"
                    value={pipelineRequest.months}
                    placeholder="e.g. 1,2,3 (optional)"
                    onChange={(e) => setPipelineRequest(prev => ({ ...prev, months: e.target.value }))}
                  />
                </div>
                <div className="pipeline-control-row">
                  <label className="pipeline-label">Sentinel Option</label>
                  <select
                    className="pipeline-input"
                    value={pipelineRequest.sentinel_option}
                    onChange={(e) => setPipelineRequest(prev => ({ ...prev, sentinel_option: e.target.value }))}
                  >
                    <option value="fetch">fetch</option>
                    <option value="metadata">metadata</option>
                  </select>
                </div>
                <div className="pipeline-control-row">
                  <label className="pipeline-label">RS Sensor</label>
                  <select
                    className="pipeline-input"
                    value={pipelineRequest.sensor}
                    onChange={(e) => setPipelineRequest(prev => ({ ...prev, sensor: e.target.value }))}
                  >
                    <option value="sentinel30">sentinel30</option>
                    <option value="landsat30">landsat30</option>
                  </select>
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
                  <label className="pipeline-label">Index</label>
                  <select
                    className="pipeline-input"
                    value={pipelineRequest.index}
                    onChange={(e) => setPipelineRequest(prev => ({ ...prev, index: e.target.value }))}
                  >
                    <option value="NDVI">NDVI</option>
                    <option value="LSWI">LSWI</option>
                  </select>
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
                    {pipelineLoading ? 'Starting...' : 'Run Master Pipeline'}
                  </button>
                  <button
                    onClick={loadInferenceOutputs}
                    className="btn btn-secondary"
                  >
                    Refresh Outputs
                  </button>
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
                        disabled={step1Loading || step1Completed}
                      >
                        {step1Loading ? 'Running...' : step1Completed ? '✓ Completed' : 'Run Step 1'}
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
                      <button
                        onClick={runStep2}
                        className="btn btn-primary btn-step"
                        disabled={step2Loading || !step2Enabled || step2Completed}
                        title={!step2Enabled ? 'Complete Step 1 first' : 'Run RS preprocessing'}
                        style={{
                          opacity: step2Enabled ? 1 : 0.5,
                          cursor: step2Enabled ? 'pointer' : 'not-allowed'
                        }}
                      >
                        {step2Loading ? 'Running...' : step2Completed ? '✓ Completed' : 'Run Step 2'}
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
                      <button
                        onClick={runStep3}
                        className="btn btn-primary btn-step"
                        disabled={step3Loading || !step3Enabled || step3Completed}
                        title={!step3Enabled ? 'Complete Step 2 first' : 'Run rice inference'}
                        style={{
                          opacity: step3Enabled ? 1 : 0.5,
                          cursor: step3Enabled ? 'pointer' : 'not-allowed'
                        }}
                      >
                        {step3Loading ? 'Running...' : step3Completed ? '✓ Completed' : 'Run Step 3'}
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
                        title={!geoserverEnabled ? 'Complete Step 3 first' : 'Publish inference results to GeoServer'}
                        style={{
                          opacity: geoserverEnabled ? 1 : 0.5,
                          cursor: geoserverEnabled ? 'pointer' : 'not-allowed'
                        }}
                      >
                        {geoserverPublishing ? 'Publishing...' : 'Publish to GeoServer'}
                      </button>
                    </div>
                  </div>
                </div>
              </div>

              <div className="pipeline-status">
                <div className="pipeline-status-row">
                  <div><strong>Pipeline ID</strong>: {pipelineId || '-'}</div>
                  <div><strong>Status</strong>: {pipelineSummary?.status || '-'}</div>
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
                              <pre className="pipeline-logs">{pipelineLogs[jid]}</pre>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                ) : (
                  <div className="pipeline-hint">
                    Start a pipeline to see step status and logs here.
                  </div>
                )}

                <div className="pipeline-outputs">
                  <div className="pipeline-subtitle">Inference outputs</div>
                  <div className="pipeline-output-path">
                    <strong>Path:</strong> {inferenceOutputs?.base_dir || '-'}
                  </div>
                  {inferenceOutputs?.exists ? (
                    <ul className="pipeline-outputs-list">
                      {(inferenceOutputs.items || []).slice(0, 200).map((it) => (
                        <li key={it.path} className="pipeline-output-item">
                          <span className="pipeline-output-name">{it.is_dir ? 'DIR' : 'FILE'}: {it.path}</span>
                          {!it.is_dir && (
                            <span className="pipeline-output-size">{Math.round((it.size_bytes || 0) / 1024)} KB</span>
                          )}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <div className="pipeline-hint">No inference outputs found yet.</div>
                  )}
                </div>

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

