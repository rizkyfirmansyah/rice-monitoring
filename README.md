# Rice Monitoring Pipeline Middleware

A comprehensive middleware system for orchestrating Sentinel data processing and rice paddy monitoring using machine learning inference. This system provides APIs, job management, and GeoServer integration for publishing geospatial results.

## Features

- **Pipeline Orchestration**: Manage and execute data processing pipelines
- **Job Management**: Track and monitor background jobs (Sentinel download, preprocessing, training, inference)
- **GeoServer Integration**: Automatically publish ML inference outputs as GeoServer layers
- **Configuration Management**: Web-based UI for managing environment variables
- **RESTful API**: Complete REST API for all operations
- **PostGIS Database**: Geospatial database for storing metadata
- **Docker Compose**: Easy deployment with all services containerized

## Architecture

```
┌─────────────────┐
│   FastAPI API   │ ← REST API + Config Manager UI
└────────┬────────┘
         │
    ┌────┴────┬──────────┬────────────┐
    │         │          │            │
┌───▼───┐ ┌──▼───┐  ┌───▼────┐  ┌────▼────┐
│PostGIS│ │Redis │  │GeoServer│  │ Workers │
│   DB  │ │Queue │  │  WMS   │  │  (RQ)   │
└───────┘ └──────┘  └────────┘  └─────────┘
```

## Quick Start

### Prerequisites

- Docker Engine 20.10+
- Docker Compose 2.0+
- Node.js 16+ (for frontend development)
- At least 4GB RAM available

### 1. Clone and Setup

```bash
cd monitoring-rice

# Copy environment file
cp env.example .env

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
cd frontend
npm install
npm run build
cd ..
```

### 4. Access Services

- **API Documentation**: http://localhost:8000/docs
- **Configuration Manager**: http://localhost:8000/config
- **GeoServer Web UI**: http://localhost:8080/geoserver/web
- **API Health Check**: http://localhost:8000/health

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
  - Configuration management API
  - GeoServer integration endpoints
  - Static file serving for React frontend

### GeoServer

- **Port**: 8080
- **Purpose**: Publish inference outputs as WMS/WCS layers
- **Default Credentials**: `admin/geoserver`
- **Workspace**: `rice_monitoring` (configurable)

## Configuration

### Environment Variables

Key environment variables (set in `.env` file):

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

#### Data Directories
```env
DATA_BASE_DIR=/app/data
BALI_BASE_DIR=/app/data
WORKDIR_SENTINEL=/app/data/sentinel_downloads
```

### Web-Based Configuration Manager

Access the configuration manager at `http://localhost:8000/config` to:
- View all environment variables
- Edit variables with a user-friendly interface
- Add new variables
- Delete variables
- Save changes to `.env` file

## API Endpoints

### Jobs

- `POST /api/jobs` - Create a new job
- `GET /api/jobs` - List all jobs
- `GET /api/jobs/{job_id}` - Get job status
- `GET /api/jobs/{job_id}/logs` - Get job logs
- `DELETE /api/jobs/{job_id}` - Cancel a job

### Pipelines

- `POST /api/pipelines` - Create and execute a pipeline
- `GET /api/pipelines` - List all pipelines
- `GET /api/pipelines/{pipeline_id}` - Get pipeline status

### Configuration

- `GET /api/config` - Get all environment variables
- `POST /api/config` - Update environment variables
- `GET /api/config/schema` - Get variable schema/metadata

### GeoServer Integration

- `GET /api/geoserver/test` - Test GeoServer connection
- `GET /api/inference/outputs` - List inference output files
- `POST /api/geoserver/publish` - Publish a layer to GeoServer
- `POST /api/geoserver/publish-all` - Publish all outputs
- `GET /api/geoserver/layers` - List GeoServer layers
- `DELETE /api/geoserver/layers/{layer_name}` - Delete a layer

### Logs

- `GET /api/logs` - Get logs with filtering

## Usage Examples

### Create a Job

```bash
curl -X POST http://localhost:8000/api/jobs \
  -H "Content-Type: application/json" \
  -d '{
    "job_type": "rice_inference",
    "config": {
      "aoi": "Tabanan",
      "year": 2024
    }
  }'
```

### Check Job Status

```bash
curl http://localhost:8000/api/jobs/1
```

### Publish Inference Output to GeoServer

```bash
curl -X POST http://localhost:8000/api/geoserver/publish \
  -H "Content-Type: application/json" \
  -d '{
    "aoi": "Tabanan",
    "output_type": "classification"
  }'
```

### List All Inference Outputs

```bash
curl http://localhost:8000/api/inference/outputs
```

## Project Structure

```
monitoring-rice/
├── app/
│   ├── main.py              # FastAPI application
│   ├── config.py            # Configuration management
│   ├── database.py          # Database models
│   ├── orchestrator.py      # Pipeline orchestration
│   ├── services/            # Service modules
│   │   ├── geoserver_client.py    # GeoServer REST client
│   │   └── inference_manager.py   # Inference output manager
│   ├── sentinel_toolkit/    # Sentinel data processing
│   ├── rice-mapper/     # ML inference pipeline
│   └── rs-mapper/        # Remote sensing preprocessing
├── frontend/                 # React configuration manager
│   ├── src/
│   │   ├── components/
│   │   │   └── ConfigManager.js
│   │   └── App.js
│   └── package.json
├── data/                     # Data directory
│   ├── results/
│   │   └── inference/       # ML inference outputs
│   └── boundaries/           # Shapefiles
├── docker-compose.yaml       # Docker services
├── Dockerfile.api           # API container
├── Dockerfile.worker        # Worker container
├── requirements.txt         # Python dependencies
└── README.md               # This file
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
cd frontend
npm install
npm start  # Runs on http://localhost:3000
```

### Building Frontend for Production

```bash
cd frontend
npm install
npm run build
# Build output in frontend/build/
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

## ML Pipeline Integration

The middleware integrates with the WRI Rice Mapper pipeline:

1. **Sentinel-1 Download**: Download Sentinel-1 radar data
2. **Preprocessing**: Process and prepare data
3. **Training**: Train XGBoost models (optional)
4. **Inference**: Run inference on new data
5. **Publish**: Automatically publish results to GeoServer

### Inference Outputs

Inference outputs are stored in:
```
data/results/inference/
├── {AOI}_class_xgb.tif    # Classification map
└── {AOI}_prob_xgb.tif     # Probability map
```

These can be automatically published to GeoServer using the API.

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

1. Build frontend: `cd frontend && npm run build`
2. Check API is running: `curl http://localhost:8000/health`
3. Verify frontend build exists: `ls frontend/build`
4. Check browser console for errors

### Platform Warnings (Apple Silicon)

If you see platform mismatch warnings on Apple Silicon Macs, this is normal. Docker Desktop uses Rosetta 2 emulation automatically. The services will work correctly.

## Environment Variables Reference

See `env.example` for a complete list of available environment variables.

GeoStack note:
- If you are using a GeoStack *source build*, set `GEOSTACK_SRC` (or `GEOSTACK_PATH`) to your built GeoStack Python src path (e.g. `.../py_build/python/src`).

Key categories:
- **Database**: `POSTGRES_*`, `DATABASE_URL`
- **GeoServer**: `GEOSERVER_*`
- **API**: `API_HOST`, `API_PORT`, `API_RELOAD`
- **Redis**: `REDIS_*`
- **Paths**: `WORKDIR_*`, `DATA_*`, `BALI_*`
- **Processing**: `HLS_YEAR`, `DATA_YEAR`, `SENSOR`, `FREQUENCY`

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
- `data/results/**/*` - Inference outputs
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

## Related Documentation

- [Frontend README](frontend/README.md) - Frontend development guide