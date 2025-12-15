import React, { useState, useEffect } from 'react';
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
    'WORKDIR_SENTINEL', 'WORKDIR', 'DATA_BASE_DIR', 'BALI_BASE_DIR',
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

  useEffect(() => {
    loadConfig();
    loadSchema();
  }, []);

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
      
      // Update active group based on scroll position
      const groups = Object.keys(categorized).filter(cat => categorized[cat].length > 0);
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

