# Rice Monitoring Microservices

A microservice for orchestrating Sentinel & Landsat data processing and rice paddy monitoring using machine learning inference. This system provides APIs, job management, and GeoServer integration for publishing geospatial results.

## Features

- **Sequential Pipeline Orchestration**: Automated end-to-end pipeline execution (Sentinel Download → RS Preprocessing → Rice Inference → optional Rice Phenology → GeoServer Publish)
- **Rice Phenology Classification**: Time-series aware phenology engine (NDVI/LSWI/S1) with XGBoost classification, rule-based fallback, provenance tracking, and 5-stage growth mapping
- **Master Pipeline Scheduling**: Schedule recurring pipeline runs with configurable time and frequency (every N days)
- **Job Management**: Track and monitor background jobs with detailed status and logs
- **Multi-Index Support**: Process both NDVI and LSWI indices simultaneously in preprocessing
- **Database-Backed Configuration**: Runtime configuration stored in PostgreSQL (config_vars table) with web-based UI
- **GeoServer Integration**: Automatically publish ML inference outputs as GeoServer layers (WMS/WCS)
- **RESTful API**: Complete REST API for all operations with interactive documentation
- **PostGIS Database**: Geospatial database for storing metadata, jobs, pipelines, and configuration
- **Docker Compose**: Easy deployment with all services containerized

## Architecture

```
┌─────────────────────────────────────────────────────┐
│           FastAPI API (Port 8000)                   │
│  ┌──────────────────────────────────────────────┐  │
│  │  REST API + Config Manager UI (React)        │  │
│  │  - Pipeline Orchestration                     │  │
│  │  - Job Management                             │  │
│  │  - Configuration Management (DB-backed)       │  │
│  │  - Master Pipeline Scheduler (APScheduler)    │  │
│  └──────────────────────────────────────────────┘  │
└──────────────┬──────────────────────────────────────┘
               │
    ┌──────────┼──────────┬──────────────┬──────────┐
    │          │          │              │          │
┌───▼────┐ ┌──▼────┐ ┌───▼────┐  ┌──────▼──────┐  │
│PostGIS │ │ Redis │ │GeoServer│  │ RQ Workers  │  │
│   DB   │ │ Queue │ │ WMS/WCS │  │ Background  │  │
│        │ │       │ │         │  │   Jobs      │  │
│config_ │ │       │ │         │  │             │  │
│ vars   │ │       │ │         │  │             │  │
│jobs    │ │       │ │         │  │             │  │
│pipelines│ │       │ │         │  │             │  │
└────────┘ └───────┘ └─────────┘  └─────────────┘  │
```

### Pipeline Flow (Sequential Steps)

```
Step 1: Sentinel & Landsat Download
  ↓ (HLS/Sentinel data)
Step 2: RS Preprocessing (mosaic → indices → merge → count_valid)
  ↓ (NDVI + LSWI merged rasters)
Step 3: Rice Inference (timeseries → inference → merge)
  ↓ (Classification & probability rasters)
Step 4 (optional): Rice Phenology (profiles → features → XGBoost/rules → raster + GPKG)
  ↓ (5-stage phenology maps + explainable parquet outputs)
Step 5: GeoServer Publish (raster → vector/PostGIS → publish)
  ↓
Published WMS/WCS Layers (inference extent ± phenology stages)
```

## Quick Start

### Prerequisites

- Docker Engine 20.10+
- Docker Compose 2.0+
- Node.js 16+ (for frontend development)
- At least 8GB RAM available
- 300GB of free storage space

### 1. Clone and Setup

```bash
cd rice-monitoring

# Copy environment file
cp env.prod .env

# Edit .env with your configuration
nano .env  # or use your preferred editor
```

### 2. Start Services

```bash
# Start all services
docker-compose up -d

# View logs
docker-compose logs -f

# Check status
docker-compose ps
```

### 3. Build Frontend (Optional)

```bash
cd web
npm install
npm run build
cd ..
```

### 4. Access Services

- **API Documentation**: http://localhost:8000/docs
- **Configuration Manager**: http://localhost:8000/config
- **GeoServer Web UI**: http://localhost:8080/geoserver/web
- **API Health Check**: http://localhost:8000/health

The Configuration Manager provides:
- **Variables Panel**: Manage environment variables stored in database (config_vars table)
- **Pipeline Panel**: Configure and run sequential pipelines with scheduling
- **Pipeline Status**: View all running and completed pipelines with collapsible details
- **Inference Outputs**: Browse and manage inference results
- **Phenology Outputs**: Browse phenology rasters, GPKG trajectories, and classification previews

## Services

### PostgreSQL with PostGIS

- **Port**: 5432
- **Database**: `rice_monitoring` (configurable)
- **User**: `postgres` (configurable)
- **PostGIS**: Automatically enabled on initialization

### Redis

- **Port**: 6379
- **Purpose**: Job queue and caching
- **Persistence**: AOF enabled

### FastAPI Application

- **Port**: 8000
- **Features**:
  - REST API for jobs, pipelines, and logs
  - Database-backed configuration management (config_vars table)
  - Master pipeline scheduling with APScheduler (configurable time + frequency)
  - Sequential pipeline orchestration (Step 1 → 2 → 3 → optional 4 → publish)
  - GeoServer integration endpoints
  - Static file serving for React frontend (web/build/)

### GeoServer

- **Port**: 8080
- **Purpose**: Publish inference outputs as WMS/WCS layers
- **Default Credentials**: `admin/geoserver`
- **Workspace**: `rice_monitoring` (configurable)

## Configuration

### Configuration Management

The system uses a **hybrid configuration approach**:

1. **Static Configuration** (`.env` file): Used for initial bootstrap and container-level settings
2. **Runtime Configuration** (`config_vars` database table): Dynamic configuration managed through the web UI

#### Initial Setup (`.env` file)

Key environment variables for initial setup:

#### Database
```env
POSTGRES_USER=postgres
POSTGRES_PASSWORD=password
POSTGRES_DB=rice_monitoring
DATABASE_URL=postgresql://postgres:password@postgres:5432/rice_monitoring
```

#### GeoServer
```env
GEOSERVER_URL=http://geoserver:8080/geoserver
GEOSERVER_USERNAME=admin
GEOSERVER_PASSWORD=geoserver
GEOSERVER_WORKSPACE=rice_monitoring
GEOSERVER_STORE_NAME=inference_store
```

#### Data Directories (Defaults)
```env
DATA_BASE_DIR=/app/data
BALI_BASE_DIR=/app/data
WORKDIR_SENTINEL=/app/data/sentinel_downloads
```

#### Pipeline Scheduling
```env
MASTER_PIPELINE_CRON_ENABLED=true
MASTER_PIPELINE_CRON_HOUR=1
MASTER_PIPELINE_CRON_MINUTE=0
MASTER_PIPELINE_CRON_INTERVAL_DAYS=30
MASTER_PIPELINE_CRON_TIMEZONE=UTC
```

### Web-Based Configuration Manager

Access the configuration manager at `http://localhost:8000/config` to:

- **Variables Panel**:
  - View all environment variables (grouped by category)
  - Edit variables with immediate persistence to database (config_vars table)
  - Add new variables
  - Delete variables
  - Auto-save functionality for seamless updates
  - Changes take effect without server restart

- **Pipeline Panel**:
  - Configure master pipeline parameters (AOI, years, months, indices, etc.)
  - Enable optional rice phenology processing (Step 4) with configurable thresholds
  - Schedule recurring pipeline runs (time + frequency in days)
  - Run individual pipeline steps or full sequential pipeline
  - View all pipelines (running, completed, failed) with detailed status
  - Monitor pipeline logs in real-time
  - Manage inference outputs (browse, refresh, delete)

**Note**: Runtime-editable variables (like `BALI_*`, `AOI_SLUG`, etc.) are stored in the `config_vars` database table. The `.env` file serves as an initial bootstrap, and values are automatically migrated to the database on first run.

## API Endpoints

### Jobs

- `POST /api/jobs` - Create a new job
- `GET /api/jobs` - List all jobs
- `GET /api/jobs/{job_id}` - Get job status
- `GET /api/jobs/{job_id}/logs` - Get job logs
- `DELETE /api/jobs/{job_id}` - Cancel a job

### Pipelines

- `POST /api/pipelines` - Create and execute a pipeline
- `GET /api/pipelines` - List all pipelines (with limit parameter)
- `GET /api/pipelines/{pipeline_id}` - Get pipeline status with steps and results
- `POST /api/pipelines/master` - Start the master pipeline (sequential: download → preprocess → inference → optional phenology → publish)
- `GET /api/pipelines/master/schedule` - Get master pipeline schedule
- `POST /api/pipelines/master/schedule` - Update master pipeline schedule (time + interval_days)

### Configuration

- `GET /api/config` - Get all environment variables (prefers database config_vars, falls back to .env)
- `POST /api/config` - Update environment variables (writes to database config_vars table, updates in-process caches)
- `GET /api/config/schema` - Get variable schema/metadata with defaults and descriptions

### Results

- `GET /api/results/inference` - List inference output files and directories
- `DELETE /api/results/inference` - Delete all inference outputs
- `GET /api/results/phenology` - List phenology output files and directories
- `GET /api/results/phenology/table-preview` - Preview PostGIS phenology polygon tables (aggregates + sample features)
- `GET /api/results/phenology/classification-preview` - Preview explainable phenology classification parquet (per-pixel confidence + temporal attribution)

### GeoServer Integration

- `GET /api/geoserver/test` - Test GeoServer connection
- `POST /api/geoserver/publish` - Publish a layer to GeoServer
- `POST /api/geoserver/publish-all` - Publish all outputs
- `GET /api/geoserver/layers` - List GeoServer layers
- `DELETE /api/geoserver/layers/{layer_name}` - Delete a layer

### Logs

- `GET /api/logs` - Get logs with filtering

## Usage Examples

### Start Master Pipeline (Sequential Steps)

```bash
curl -X POST http://localhost:8000/api/pipelines/master \
  -H "Content-Type: application/json" \
  -d '{
    "aoi": ["Tabanan", "Gianyar"],
    "years": [2024],
    "months": [1, 2, 3, 4, 5, 6],
    "collection": "s1",
    "sensor": "sentinel30",
    "frequency": 30,
    "index": ["NDVI", "LSWI"],
    "include_training": false,
    "phenology_processing_enabled": true,
    "phenology_composite_days": 30,
    "phenology_composite_agg": "median"
  }'
```

The master pipeline will automatically execute:
1. **Step 1**: Sentinel Download (HLS/Sentinel data)
2. **Step 2**: RS Preprocessing (mosaic → indices → merge → count_valid) for each index
3. **Step 3**: Rice Inference (timeseries → inference → merge)
4. **Step 4** *(optional, when `phenology_processing_enabled=true`)*: Rice Phenology (time-series profiles → temporal features → XGBoost/rules → raster + GPKG)
5. **Publish**: GeoServer Publish (inference extent rasters; phenology stage rasters when Step 4 is enabled)

Notes:
- Step 3 now uses `auto_train_if_missing=true` by default. If the AOI-specific model does not exist yet, the service will train it once and continue inference.
- `include_training` remains optional and is useful for proactive/scheduled model refresh, but it is not required for a first-time inference run anymore.
- Phenology reads Step-3 outputs (`{AOI}_class_xgb.tif`, S1 time-series shards, NDVI/LSWI parquets). Override the extent raster with `phenology_step3_rice_extent_tif` if needed.
- Phenology thresholds are configurable via `phenology_thresholds` (rule-based fallback / pseudo-labels for XGBoost training). Defaults match the `PhenologyThresholds` dataclass in `rice_mapper_lib`.

### Schedule Master Pipeline

```bash
# Get current schedule
curl http://localhost:8000/api/pipelines/master/schedule

# Update schedule (runs daily at 02:00 UTC, every 30 days)
curl -X POST http://localhost:8000/api/pipelines/master/schedule \
  -H "Content-Type: application/json" \
  -d '{
    "scheduled_time": "02:00",
    "interval_days": 30
  }'
```

### Check Pipeline Status

```bash
# List all pipelines
curl http://localhost:8000/api/pipelines?limit=50

# Get specific pipeline details
curl http://localhost:8000/api/pipelines/1
```

### Update Configuration

```bash
# Get all config variables
curl http://localhost:8000/api/config

# Update config variables (stored in database)
curl -X POST http://localhost:8000/api/config \
  -H "Content-Type: application/json" \
  -d '{
    "BALI_BASE_DIR": "/app/data",
    "WORKDIR_SENTINEL": "/app/data/sentinel_downloads",
    "BALI_AOI_NAMES": "Tabanan,Gianyar"
  }'
```

### List Inference Outputs

```bash
curl http://localhost:8000/api/results/inference
```

### Publish to GeoServer

```bash
curl -X POST http://localhost:8000/api/geoserver/publish \
  -H "Content-Type: application/json" \
  -d '{
    "aoi": "Tabanan",
    "output_type": "classification"
  }'
```

## Project Structure

```
rice-monitoring/
├── app/
│   ├── main.py                    # FastAPI application + pipeline scheduler
│   ├── config.py                  # Settings and configuration
│   ├── database.py                # Database models (Job, PipelineExecution, ConfigVar, etc.)
│   ├── orchestrator.py            # Sequential pipeline orchestration
│   ├── services/                  # Service modules
│   │   ├── geoserver.py          # GeoServer REST client
│   │   ├── config_store.py       # Runtime config cache (DB-backed)
│   │   ├── config_resolver.py    # Template variable resolution
│   │   ├── sentinel_toolkit_lib/ # Sentinel data processing
│   │   ├── rs_mapper_lib/        # Remote sensing preprocessing
│   │   └── rice_mapper_lib/      # ML inference + phenology pipeline
│   │       └── models/phenology/ # Time-series phenology package
│   │           ├── __init__.py   # run_phenology_classification (public API)
│   │           ├── engine.py     # run_phenology_engine orchestration
│   │           ├── io.py         # NDVI/LSWI/S1 loaders + band-date resolution
│   │           ├── profiles.py   # Composite time-series profiles
│   │           ├── features.py   # Temporal feature engineering
│   │           ├── classifier.py # XGBoost + rule-based stages
│   │           ├── trajectory.py # phenology_timeseries.gpkg
│   │           ├── provenance.py # Image/observation provenance
│   │           └── constants.py  # Stage definitions (1–5)
│   └── api/                       # API route modules (if any)
├── web/                           # React configuration manager
│   ├── src/
│   │   ├── components/
│   │   │   └── ConfigManager/
│   │   │       ├── ConfigManagerApp.js  # Main app component
│   │   │       ├── VariablesPanel.js    # Config variables UI
│   │   │       ├── PipelinePanel.js     # Pipeline controls & status
│   │   │       ├── NavSidebar.js        # Navigation
│   │   │       ├── utils.js             # Utilities
│   │   │       └── ConfigManager.css    # Styles
│   │   ├── App.js
│   │   └── App.css
│   ├── build/                     # Production build (served by FastAPI)
│   └── package.json
├── data/                          # Data directory (mounted volume)
│   ├── results/
│   │   ├── inference/            # ML inference outputs (rasters + vectors)
│   │   └── phenology/            # Phenology rasters, parquets, GPKG, provenance
│   ├── boundaries/                # Administrative shapefiles
│   ├── sentinel_downloads/        # Downloaded Sentinel/HLS data
│   └── mosaic_imageries/          # Preprocessed mosaics and indices
├── docker-compose.yaml            # Docker services (API, workers, DB, Redis, GeoServer)
├── docker-compose.rq.yaml         # RQ worker services
├── Dockerfile.api                 # API container
├── Dockerfile.worker              # Worker container
├── requirements.txt               # Python dependencies
├── environment.yml                # Conda environment (if used)
├── alembic/                       # Database migrations
└── README.md                      # This file
```

## Development

### Running Locally (without Docker)

```bash
# Install Python dependencies
pip install -r requirements.txt

# Set up environment variables
cp env.example .env
# Edit .env

# Initialize database
python init_db.py

# Run API
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### Frontend Development

```bash
cd web
npm install
npm start  # Runs on http://localhost:3000 (proxy to API at :8000)
```

### Building Frontend for Production

```bash
cd web
npm install
npm run build
# Build output in web/build/ (served by FastAPI at /config)
```

## Docker Commands

```bash
# Start all services
docker-compose up -d

# Stop all services
docker-compose down

# View logs
docker-compose logs -f

# Restart a service
docker-compose restart api

# Rebuild and restart
docker-compose up -d --build api

# Execute command in container
docker-compose exec api python init_db.py
```

## Pipeline Steps Detail

The system executes a **sequential master pipeline** with 3 core steps plus optional phenology and publish:

### Step 1: Sentinel Download
- Downloads Sentinel-1/2 and HLS (HLSS30/HLSL30/ECO) data
- Supports multiple collections, years, and months
- Stores outputs under `WORKDIR_SENTINEL` (default: `/app/data/sentinel_downloads`)
- Tracks downloaded files in `imagery_files` database table for deduplication

**Download sources and credentials:**

| Collection | Primary | Fallback | Credentials |
|------------|---------|----------|-------------|
| HLS/ECO (HLSS30, HLSL30, ECO_L2T_STARS) | NASA Earthdata | — | `~/.netrc` → `urs.earthdata.nasa.gov` |
| Sentinel-1/2 | Earthdata URS + Copernicus catalogue | Copernicus Data Space Ecosystem (CDSE) | Primary: `~/.netrc` (mounted as `/root/.netrc` in Docker). Fallback: `CDSE_USERNAME`, `CDSE_PASSWORD` in `.env` |

When S1/S2 primary download (via Earthdata/catalogue.copernicus.gov.au) fails, the service automatically retries from CDSE using account credentials from `.env`.

**Setup:**
- `.netrc` format (one line per machine): `machine <host> login <user> password <pass>`
- Required entries: `urs.earthdata.nasa.gov`, `catalogue.copernicus.gov.au`
- CDSE fallback: Create account at https://dataspace.copernicus.eu/, add `CDSE_USERNAME` and `CDSE_PASSWORD` to `.env`

### Step 2: RS Preprocessing
- **Mosaic**: Combines HLS tiles by sensor (S30/L30)
- **Indices**: Computes NDVI and LSWI indices
- **Merge**: Merges indices by frequency (e.g., 30-day composites)
- **Count Valid**: Validates pixel counts
- Supports **multi-index processing** (default: NDVI + LSWI)
- Outputs stored in `mosaic_imageries/{frequency}day/` (e.g., `30day/`)

### Step 3: Rice Inference
- **Timeseries**: Prepares time series data for ML inference
- **Inference**: Runs XGBoost model inference
- **Merge**: Merges inference results across AOIs
- Optional training step can be included
- Outputs stored in `results/inference/`

### Step 4: Rice Phenology *(optional)*

Enabled with `phenology_processing_enabled=true` in the master pipeline or via the Configuration Manager UI.

The phenology module lives at `app/services/rice_mapper_lib/models/phenology/` and exposes `run_phenology_classification()` (delegates to `run_phenology_engine()`). It replaces the earlier rule-only pipeline with a **time-series aware engine** (`engine: time_series_v2`).

**Inputs** (resolved automatically per AOI unless overridden):
- Step-3 rice extent GeoTIFF (`{AOI}_class_xgb.tif` by default)
- S1 time-series shards (`{AOI}_ts_12d_sg_shards/`)
- NDVI and LSWI inference parquets (`ndvi/{AOI}_ndvi.parquet`, `lswi/{AOI}_lswi.parquet`)
- Optical band dates from HLS merged rasters, valid-values COGs, or Sentinel-2 L2A scenes (`optical_source`: `auto`, `hls`, or `s2`)

**Pipeline stages** (inside `run_phenology_engine`):
1. Load NDVI / LSWI / S1 observations (preserve dates + sensors; filter to rice pixels)
2. Build `phenology_profiles.parquet` (per-pixel composite time series)
3. Engineer temporal features (slopes, amplitudes, peak/flood/harvest dates)
4. Classify with XGBoost (auto-trains from rule pseudo-labels if no model exists); rule-only fallback via `--no-xgb` or `use_xgboost=false`
5. Write explainable outputs, trajectory GPKG, and image/observation provenance tables
6. Emit backward-compatible classification GeoTIFF masked to Step-3 rice extent

**Phenology stages** (raster class values):

| Class | Stage |
|-------|-------|
| 1 | flooded |
| 2 | vegetative |
| 3 | generative |
| 4 | harvest |
| 5 | fallow |

**Outputs** stored in `results/phenology/`:

```
results/phenology/
├── phenology_profiles.parquet
├── phenology_timeseries.gpkg
├── image_provenance.parquet
├── {AOI}_phenology_xgb.joblib
├── {AOI}_phenology_s1s2_{N}d_{YYYYMM}_classification.parquet
├── {AOI}_phenology_s1s2_{N}d_{YYYYMM}_temporal_features.parquet
├── {AOI}_phenology_s1s2_{N}d_{YYYYMM}_features.parquet
├── {AOI}_phenology_s1s2_{N}d_{YYYYMM}_observation_provenance.parquet
└── {AOI}_phenology_s1s2_{N}d_{YYYYMM}.tif
```

**CLI** (inside worker container):

```bash
python -m app.services.rice_mapper_lib.models.phenology --aoi Tabanan
python -m app.services.rice_mapper_lib.models.phenology --aoi Tabanan --no-xgb
python -m app.services.rice_mapper_lib.models.phenology --aoi Tabanan --retrain-xgb
```

### Step 5: GeoServer Publish
- Converts classification rasters to vector format (or PostGIS upsert for phenology)
- Publishes inference extent layers (`*_class_xgb.tif`) and, when phenology is enabled, stage rasters (`*_phenology_*.tif`) with dedicated `phenology_stages` SLD styling
- Supports automatic layer naming and workspace management (`inference_store` / `rice_phenology`)

### Inference Outputs

Inference outputs are stored in:
```
data/results/inference/
├── {AOI}_class_xgb.tif      # Classification map (raster)
├── {AOI}_prob_xgb.tif       # Probability map (raster)
└── vectors/
    └── {AOI}_rice_classification     # Vectorized outputs (Shapefile)
```

These can be automatically published to GeoServer via the publish step or manually using the API.

### Phenology Outputs

Phenology outputs are stored in `data/results/phenology/` (see Step 4 above). Key deliverables:

- **Classification raster**: `{AOI}_phenology_s1s2_{N}d_{YYYYMM}.tif` — 5-stage map masked to rice extent
- **Trajectory GPKG**: `phenology_timeseries.gpkg` — per-pixel composite trajectories with class attributes
- **Explainable classification**: `*_classification.parquet` — per-pixel `class_name`, `confidence_score`, temporal attribution, and `supporting_observations`
- **Provenance**: `image_provenance.parquet` and `*_observation_provenance.parquet` — traceability back to source scenes/composites

Preview via API:

```bash
curl "http://localhost:8000/api/results/phenology"
curl "http://localhost:8000/api/results/phenology/classification-preview?sample_limit=10"
curl "http://localhost:8000/api/results/phenology/table-preview"
```

## GeoServer Integration

### Publishing Layers

1. **Single Layer**:
   ```bash
   POST /api/geoserver/publish
   {
     "aoi": "Tabanan",
     "output_type": "classification"
   }
   ```

2. **All Outputs**:
   ```bash
   POST /api/geoserver/publish-all
   ```

3. **Phenology layers** (automatic when `phenology_processing_enabled=true`):
   The master pipeline runs a `geoserver_publish_phenology` step that polygonizes `results/phenology/*_phenology_*.tif`, upserts to PostGIS, and publishes with the `phenology_stages` style (`rice_phenology` store).

### Accessing Published Layers

- **WMS**: `http://localhost:8080/geoserver/rice_monitoring/wms?service=WMS&version=1.1.0&request=GetMap&layers=rice_monitoring:tabanan_class_xgb`
- **WCS**: `http://localhost:8080/geoserver/rice_monitoring/wcs?service=WCS&version=1.0.0&request=GetCoverage&coverage=rice_monitoring:tabanan_class_xgb`
- **Web UI**: `http://localhost:8080/geoserver/web/?workspace=rice_monitoring#/layers/tabanan_class_xgb`

## Troubleshooting

### Services Won't Start

1. Check logs: `docker-compose logs`
2. Verify ports aren't in use
3. Check disk space: `df -h`
4. Verify Docker is running: `docker ps`

### Database Connection Issues

1. Check PostgreSQL is healthy: `docker-compose ps postgres`
2. Verify credentials in `.env`
3. Check connection string format

### GeoServer Not Accessible

1. Wait for GeoServer to fully start (60+ seconds)
2. Check logs: `docker-compose logs geoserver`
3. Verify port mapping: `docker-compose ps geoserver`
4. Test REST API: `curl http://localhost:8080/geoserver/rest/about/version.json`

### Configuration Manager Not Loading

1. Build frontend: `cd web && npm run build`
2. Check API is running: `curl http://localhost:8000/health`
3. Verify frontend build exists: `ls web/build`
4. Check browser console for errors
5. Verify static file serving: `curl http://localhost:8000/config`

### Platform Warnings (Apple Silicon)

If you see platform mismatch warnings on Apple Silicon Macs, this is normal. Docker Desktop uses Rosetta 2 emulation automatically. The services will work correctly.

## Environment Variables Reference

See `env.example` for a complete list of available environment variables.

### Static Configuration (.env file)
Key categories for initial setup:
- **Database**: `POSTGRES_*`, `DATABASE_URL`
- **GeoServer**: `GEOSERVER_*`
- **API**: `API_HOST`, `API_PORT`, `API_RELOAD`
- **Redis**: `REDIS_*`
- **Pipeline Scheduling**: `MASTER_PIPELINE_CRON_*`
- **Data Access**: `CDSE_USERNAME`, `CDSE_PASSWORD` (S1/S2 fallback via Copernicus Data Space Ecosystem)

### Runtime Configuration (config_vars database table)
These can be edited via the web UI and take effect immediately:
- **Paths**: `WORKDIR_*`, `DATA_*`, `BALI_*`
- **Processing**: `HLS_YEAR`, `DATA_YEAR`, `SENSOR`, `FREQUENCY`, `INDEX`, `VALID_VALUES_*`
- **Phenology**: `phenology_processing_enabled`, `phenology_composite_days`, `phenology_composite_agg`, `phenology_thresholds` (via master pipeline API / UI)
- **AOI Management**: `AOI_SLUG`, `BALI_AOI_NAMES`
- **GeoServer**: Can be overridden at runtime

**Note**: Variables starting with `BALI_*` and `AOI_SLUG` are automatically migrated from `.env` to the database on first run.

## API Documentation

Interactive API documentation is available at:
- **Swagger UI**: http://localhost:8000/docs
- **ReDoc**: http://localhost:8000/redoc

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Test thoroughly
5. Submit a pull request

## License

[Add your license information here]

## Support

For issues and questions:
- Check the API documentation at `/docs`
- Review logs: `docker-compose logs`
- Check the troubleshooting section above

## Git and Large Files

### Large Data Files

Large data files (`.parquet`, `.tif`, `.geotiff`, etc.) are excluded from git via `.gitignore` because they exceed GitHub's 100MB file size limit.

**Excluded patterns:**
- `*.parquet` - Parquet data files
- `*.tif`, `*.tiff`, `*.geotiff` - GeoTIFF raster files
- `*.joblib`, `*.pkl` - Model files
- `data/boundaries/dem/*` - DEM data files
- `data/results/inference/**/*` - Inference outputs
- `data/results/phenology/**/*` - Phenology outputs
- `data/sentinel_downloads/**/*` - Downloaded satellite data

**To handle large files:**

1. **Use Git LFS** (if needed):
   ```bash
   git lfs install
   git lfs track "*.parquet"
   git lfs track "*.tif"
   git add .gitattributes
   ```

2. **Store data externally**: Use cloud storage (S3, Google Cloud Storage, etc.) and reference paths in configuration

3. **Keep data local**: Data files should be generated/placed locally and not committed to git

### Removing Large Files from Git History

If large files were already committed:

```bash
# Remove from git cache (but keep local files)
git rm --cached data/boundaries/dem/*.parquet
git rm --cached data/boundaries/dem/*.tif

# Commit the removal
git commit -m "Remove large data files from git"

# If already pushed, you may need to use git filter-branch or BFG Repo-Cleaner
```

## Database Schema

### Key Tables

- **`jobs`**: Individual job executions (sentinel_download, rs_preprocessing, rice_inference, etc.)
- **`pipeline_executions`**: Master pipeline runs with step status
- **`config_vars`**: Runtime configuration variables (key-value pairs)
- **`imagery_files`**: Registry of downloaded imagery files (deduplication)
- **`pipeline_artifacts`**: Output files/directories from pipeline steps
- **`log_entries`**: Structured log entries linked to jobs

## Related Documentation

- See `web/README.md` (if present) for frontend development guide