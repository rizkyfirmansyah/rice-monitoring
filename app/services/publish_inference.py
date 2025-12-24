"""Pipeline step to convert inference TIF files to GeoServer layers"""
import os
import sys
from pathlib import Path
from typing import List, Optional, Dict, Any, Literal, Union
import argparse
import logging

# Disable OpenCL before importing GDAL/GeoStack
os.environ.setdefault("CPL_OPENCL", "NO")
os.environ.setdefault("OPENCV_OPENCL_RUNTIME", "disabled")
os.environ.setdefault("OPENCV_OPENCL_DEVICE", "disabled")

try:
    import geopandas as gpd
    from osgeo import gdal, ogr, osr
    import rasterio
    from rasterio.features import shapes
    import numpy as np
except ImportError as e:
    print(f"Required libraries not installed: {e}", file=sys.stderr)
    sys.exit(1)

from app.services.geoserver import GeoServerClient
from app.config import settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def polygonize_tif(input_tif: Path, output_shp: Path, class_value: int = 1) -> bool:
    """
    Convert binary TIF to vector polygons.
    
    Args:
        input_tif: Input TIF file path
        output_shp: Output shapefile path
        class_value: Value to extract (1 = rice, 0 = non-rice)
    
    Returns:
        True if successful, False otherwise
    """
    try:
        # Read raster
        with rasterio.open(input_tif) as src:
            data = src.read(1)
            transform = src.transform
            crs = src.crs
        
        # Create mask for the class value
        mask = (data == class_value)
        
        if not np.any(mask):
            logger.warning(f"No pixels with value {class_value} found in {input_tif}")
            return False
        
        # Polygonize
        results = (
            {"properties": {"class": class_value, "value": int(v)}, "geometry": s}
            for i, (s, v) in enumerate(shapes(data, mask=mask, transform=transform))
        )
        
        # Create GeoDataFrame
        gdf = gpd.GeoDataFrame.from_features(results, crs=crs)
        
        # Simplify geometries (optional, reduces file size)
        if len(gdf) > 0:
            # Remove very small polygons (noise)
            gdf = gdf[gdf.geometry.area > 0.0001]  # Adjust threshold as needed
            
            # Dissolve adjacent polygons with same class
            gdf = gdf.dissolve(by="class")
            gdf = gdf.reset_index()
        
        # Ensure output directory exists
        output_shp.parent.mkdir(parents=True, exist_ok=True)
        
        # Save to shapefile
        gdf.to_file(output_shp, driver="ESRI Shapefile")
        logger.info(f"Created shapefile: {output_shp} with {len(gdf)} features")
        
        return True
        
    except Exception as e:
        logger.error(f"Error polygonizing {input_tif}: {e}")
        return False


def create_rice_style_sld() -> str:
    """Create SLD style for rice classification (binary: rice/non-rice)"""
    return '''<?xml version="1.0" encoding="UTF-8"?>
<StyledLayerDescriptor version="1.0.0" xmlns="http://www.opengis.net/sld"
  xmlns:ogc="http://www.opengis.net/ogc"
  xmlns:xlink="http://www.w3.org/1999/xlink"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xsi:schemaLocation="http://www.opengis.net/sld
    http://schemas.opengis.net/sld/1.0.0/StyledLayerDescriptor.xsd">
  <NamedLayer>
    <Name>rice_classification</Name>
    <UserStyle>
      <Title>Rice Classification</Title>
      <FeatureTypeStyle>
        <Rule>
          <Name>Rice</Name>
          <Filter>
            <PropertyIsEqualTo>
              <PropertyName>class</PropertyName>
              <Literal>1</Literal>
            </PropertyIsEqualTo>
          </Filter>
          <PolygonSymbolizer>
            <Fill>
              <CssParameter name="fill">#90EE90</CssParameter>
              <CssParameter name="fill-opacity">0.7</CssParameter>
            </Fill>
            <Stroke>
              <CssParameter name="stroke">#228B22</CssParameter>
              <CssParameter name="stroke-width">0.5</CssParameter>
            </Stroke>
          </PolygonSymbolizer>
        </Rule>
        <Rule>
          <Name>Non-Rice</Name>
          <Filter>
            <PropertyIsEqualTo>
              <PropertyName>class</PropertyName>
              <Literal>0</Literal>
            </PropertyIsEqualTo>
          </Filter>
          <PolygonSymbolizer>
            <Fill>
              <CssParameter name="fill">#D3D3D3</CssParameter>
              <CssParameter name="fill-opacity">0.3</CssParameter>
            </Fill>
            <Stroke>
              <CssParameter name="stroke">#808080</CssParameter>
              <CssParameter name="stroke-width">0.3</CssParameter>
            </Stroke>
          </PolygonSymbolizer>
        </Rule>
      </FeatureTypeStyle>
    </UserStyle>
  </NamedLayer>
</StyledLayerDescriptor>'''


def publish_tif_as_raster(tif_path: Path, layer_name: str, 
                          geoserver_client: GeoServerClient) -> bool:
    """Publish TIF file directly as raster layer in GeoServer"""
    try:
        # Ensure workspace exists
        geoserver_client.create_workspace()
        
        # Create coverage store pointing to the directory containing TIF files
        # Each TIF needs its own store, so use layer_name as store_name
        store_name = f"raster_{layer_name}"
        store_path = str(tif_path.parent)
        geoserver_client.create_datastore(store_name, store_type="coverage", path=store_path)
        
        # Publish raster layer (coverage) - specify the TIF filename
        # Note: GeoServer will look for the file in the store path
        success = geoserver_client.publish_raster_layer(layer_name, store_name)
        
        if success:
            logger.info(f"Published raster layer '{layer_name}' from {tif_path}")
        
        return success
        
    except Exception as e:
        logger.error(f"Failed to publish raster layer: {e}")
        return False


PublishResult = Union[Literal["published"], Literal["skipped_no_pixels"], Literal["failed"]]


def publish_tif_as_vector(
    tif_path: Path,
    layer_name: str,
    geoserver_client: GeoServerClient,
    output_dir: Path,
    class_value: int = 1,
) -> PublishResult:
    """Convert TIF to vector and publish as vector layer in GeoServer"""
    try:
        # Convert TIF to shapefile
        output_shp = output_dir / f"{layer_name}.shp"
        
        if not polygonize_tif(tif_path, output_shp, class_value):
            # Common, non-fatal case: there are no class=1 pixels → nothing to publish.
            # Treat as skipped so the overall publish job doesn't fail the whole batch.
            logger.warning(f"Skipping vector publish; no class={class_value} pixels in {tif_path}")
            return "skipped_no_pixels"
        
        # Ensure workspace exists
        geoserver_client.create_workspace()
        
        # Create data store pointing to shapefile directory
        store_name = "inference_vectors"
        store_path = str(output_dir)
        geoserver_client.create_datastore(store_name, store_type="file", path=store_path)
        
        # Create and apply style
        style_name = "rice_classification"
        sld_content = create_rice_style_sld()
        geoserver_client.create_style(style_name, sld_content)
        
        # Publish vector layer
        success = geoserver_client.publish_vector_layer(layer_name, store_name, style_name)
        
        if success:
            logger.info(f"Published vector layer '{layer_name}' from {tif_path}")
            return "published"
        return "failed"
        
    except Exception as e:
        logger.error(f"Failed to publish vector layer: {e}")
        return "failed"


def process_inference_results(
    input_dir: Path,
    output_format: str = "vector",  # "vector" or "raster"
    output_dir: Optional[Path] = None,
    class_value: int = 1,
    pattern: str = "*_class_xgb.tif"
) -> Dict[str, Any]:
    """
    Process all inference TIF files and publish to GeoServer.
    
    Args:
        input_dir: Directory containing inference TIF files
        output_format: "vector" or "raster"
        output_dir: Directory for output shapefiles (if vector)
        class_value: Class value to extract (1 = rice)
        pattern: File pattern to match
    
    Returns:
        Dictionary with processing results
    """
    results = {
        "processed": [],
        "failed": [],
        "skipped": [],
        "total": 0
    }
    
    # Initialize GeoServer client
    geoserver_client = GeoServerClient()
    
    # Find all matching TIF files
    tif_files = list(input_dir.glob(pattern))
    results["total"] = len(tif_files)
    
    logger.info(f"Found {len(tif_files)} inference files to process")
    
    for tif_path in tif_files:
        # Extract layer name from filename (e.g., "Gianyar_class_xgb" -> "Gianyar")
        layer_name = tif_path.stem.replace("_class_xgb", "").replace("_", "_")
        
        try:
            if output_format == "vector":
                if output_dir is None:
                    output_dir = input_dir / "vectors"
                
                outcome = publish_tif_as_vector(
                    tif_path, layer_name, geoserver_client, 
                    output_dir, class_value
                )
            else:  # raster
                success = publish_tif_as_raster(tif_path, layer_name, geoserver_client)
                outcome = "published" if success else "failed"
            
            if outcome == "published":
                results["processed"].append(str(tif_path))
            elif outcome == "skipped_no_pixels":
                results["skipped"].append(str(tif_path))
            else:
                results["failed"].append(str(tif_path))
                
        except Exception as e:
            logger.error(f"Error processing {tif_path}: {e}")
            results["failed"].append(str(tif_path))
    
    return results


def main():
    parser = argparse.ArgumentParser(
        description="Convert inference TIF files to GeoServer layers"
    )
    parser.add_argument(
        "--input-dir",
        type=str,
        required=True,
        help="Directory containing inference TIF files (e.g., results/inference/)"
    )
    parser.add_argument(
        "--output-format",
        type=str,
        choices=["vector", "raster"],
        default="vector",
        help="Output format: vector (recommended) or raster"
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        help="Output directory for shapefiles (if vector format)"
    )
    parser.add_argument(
        "--class-value",
        type=int,
        default=1,
        help="Class value to extract (1 = rice, 0 = non-rice)"
    )
    parser.add_argument(
        "--pattern",
        type=str,
        default="*_class_xgb.tif",
        help="File pattern to match (default: *_class_xgb.tif)"
    )
    
    args = parser.parse_args()
    
    input_dir = Path(args.input_dir)
    if not input_dir.exists():
        logger.error(f"Input directory does not exist: {input_dir}")
        sys.exit(1)
    
    output_dir = Path(args.output_dir) if args.output_dir else None
    
    results = process_inference_results(
        input_dir=input_dir,
        output_format=args.output_format,
        output_dir=output_dir,
        class_value=args.class_value,
        pattern=args.pattern
    )
    
    logger.info(f"Processing complete:")
    logger.info(f"  Total files: {results['total']}")
    logger.info(f"  Processed: {len(results['processed'])}")
    logger.info(f"  Skipped (no class pixels): {len(results.get('skipped', []))}")
    logger.info(f"  Failed: {len(results['failed'])}")
    
    if results["failed"]:
        logger.warning(f"Failed files: {results['failed']}")
        sys.exit(1)
    
    sys.exit(0)


if __name__ == "__main__":
    main()

