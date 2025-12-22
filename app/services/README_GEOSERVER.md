# GeoServer Publishing Pipeline

## Overview

This pipeline converts inference TIF files (binary classification: 0 = non-rice, 1 = rice) to GeoServer REST service layers.

## TIF vs Vector: Which is More Efficient?

### **Recommendation: Vector (Shapefile) for Binary Classification**

For binary classification data (rice/non-rice), **vector format is generally more efficient** for REST services:

#### Advantages of Vector:
1. **Better for Querying**: Can filter by attributes (e.g., "show only rice areas")
2. **Better for Styling**: Different colors/styles for rice vs non-rice polygons
3. **Smaller File Size**: After polygonization, vector files are often smaller than high-resolution rasters
4. **Faster Rendering**: GeoServer can render vector layers faster for web mapping
5. **Attribute Support**: Can add metadata (area, district, date, etc.)
6. **Better for Analysis**: Easier to calculate statistics, intersections, etc.

#### When to Use Raster (TIF):
- Very high resolution data (sub-meter pixels)
- Continuous data (not binary classification)
- When you need pixel-level precision
- When file size is not a concern

### For Your Use Case (Binary Classification):
**Use Vector format** - it's more efficient for:
- Web mapping applications
- REST API queries
- Styling and visualization
- Future analysis and integration

## Usage

### As a Pipeline Step

Add to your pipeline configuration:

```json
{
  "name": "publish_to_geoserver",
  "type": "geoserver_publish",
  "config": {
    "input_dir": "results/inference",
    "output_format": "vector",
    "output_dir": "results/inference/vectors",
    "class_value": 1,
    "pattern": "*_class_xgb.tif"
  }
}
```

### Standalone Script

```bash
python -m app.services.publish_inference \
  --input-dir results/inference \
  --output-format vector \
  --output-dir results/inference/vectors \
  --class-value 1 \
  --pattern "*_class_xgb.tif"
```

## Configuration

### Environment Variables

Set in `.env` or docker-compose:

```env
GEOSERVER_URL=http://geoserver:8080/geoserver
GEOSERVER_USERNAME=admin
GEOSERVER_PASSWORD=geoserver
GEOSERVER_WORKSPACE=rice_monitoring
GEOSERVER_STORE_NAME=inference_store
```

### Pipeline Config Options

- `input_dir`: Directory containing TIF files (default: "results/inference")
- `output_format`: "vector" (recommended) or "raster" (default: "vector")
- `output_dir`: Directory for output shapefiles (if vector, default: input_dir/vectors)
- `class_value`: Value to extract (1 = rice, 0 = non-rice, default: 1)
- `pattern`: File pattern to match (default: "*_class_xgb.tif")

## Output

### Vector Format
- Creates shapefiles in `output_dir`
- Publishes as vector layers in GeoServer
- Applies default style (green for rice, gray for non-rice)
- Layer names: extracted from filename (e.g., "Gianyar_class_xgb.tif" → "Gianyar")

### Raster Format
- Publishes TIF files directly as raster layers
- No conversion step
- Larger file sizes but preserves pixel-level detail

## GeoServer REST API Endpoints

After publishing, layers are available at:

- **WMS**: `http://geoserver:8080/geoserver/rice_monitoring/wms?service=WMS&version=1.1.0&request=GetMap&layers=rice_monitoring:Gianyar&...`
- **WFS**: `http://geoserver:8080/geoserver/rice_monitoring/wfs?service=WFS&version=1.1.0&request=GetFeature&typeName=rice_monitoring:Gianyar&...`
- **REST**: `http://geoserver:8080/geoserver/rest/layers/rice_monitoring:Gianyar`

## Example Pipeline

```json
{
  "name": "full_pipeline_with_geoserver",
  "steps": [
    {
      "name": "inference",
      "type": "rice_inference",
      "config": { ... }
    },
    {
      "name": "publish_to_geoserver",
      "type": "geoserver_publish",
      "config": {
        "input_dir": "results/inference",
        "output_format": "vector",
        "class_value": 1
      }
    }
  ]
}
```


