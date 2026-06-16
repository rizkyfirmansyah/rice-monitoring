"""Pipeline step to convert inference TIF files to GeoServer layers"""
import os
import sys
import re
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Dict, Any, Literal, Union
import argparse
import logging
from sqlalchemy import text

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
from app.database import engine

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


PHENOLOGY_CLASS_NAMES: Dict[int, str] = {
    1: "flooded",
    2: "vegetative",
    3: "generative",
    4: "harvest",
    5: "fallow",
}


def polygonize_tif(input_tif: Path, output_shp: Optional[Path], class_value: int = 1) -> Optional["gpd.GeoDataFrame"]:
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
            return None
        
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
        
        if output_shp is not None:
            # Ensure output directory exists
            output_shp.parent.mkdir(parents=True, exist_ok=True)

            # Save to shapefile
            gdf.to_file(output_shp, driver="ESRI Shapefile")
            logger.info(f"Created shapefile: {output_shp} with {len(gdf)} features")
        
        return gdf
        
    except Exception as e:
        logger.error(f"Error polygonizing {input_tif}: {e}")
        return None


def polygonize_phenology_tif(input_tif: Path, output_shp: Optional[Path]) -> Optional["gpd.GeoDataFrame"]:
    """Convert phenology-class TIF (classes 1..5) to vector polygons with attributes."""
    try:
        with rasterio.open(input_tif) as src:
            data = src.read(1)
            transform = src.transform
            crs = src.crs

        valid_values = np.array(sorted(PHENOLOGY_CLASS_NAMES.keys()), dtype=np.int16)
        mask = np.isin(data, valid_values)
        if not np.any(mask):
            logger.warning(f"No phenology class pixels found in {input_tif}")
            return None

        results = (
            {
                "properties": {
                    "class": int(v),
                    "class_name": PHENOLOGY_CLASS_NAMES.get(int(v), f"class_{int(v)}"),
                    "source": "phenology",
                },
                "geometry": s,
            }
            for s, v in shapes(data, mask=mask, transform=transform)
            if int(v) in PHENOLOGY_CLASS_NAMES
        )
        gdf = gpd.GeoDataFrame.from_features(results, crs=crs)
        if gdf.empty:
            return None

        gdf["class"] = gdf["class"].astype(int)
        gdf["class_name"] = gdf["class"].map(PHENOLOGY_CLASS_NAMES).fillna(gdf["class_name"])

        if output_shp is not None:
            output_shp.parent.mkdir(parents=True, exist_ok=True)
            gdf.to_file(output_shp, driver="ESRI Shapefile")
            logger.info(f"Created phenology shapefile: {output_shp} with {len(gdf)} features")

        return gdf
    except Exception as e:
        logger.error(f"Error polygonizing phenology tif {input_tif}: {e}")
        return None


def _sanitize_table_name(name: str) -> str:
    safe = re.sub(r"[^0-9A-Za-z_]+", "_", str(name or "").strip()).strip("_").lower()
    return safe or "rice_classification"


def _sanitize_store_name(name: Optional[str], *, default: str = "inference_store") -> str:
    safe = re.sub(r"[^0-9A-Za-z_]+", "_", str(name or "").strip()).strip("_").lower()
    if not safe or safe in {"rice_classification", "rice"}:
        return default
    return safe


def _layer_name_from_tif(tif_path: Path) -> str:
    stem = tif_path.stem
    for suffix in ("_class_xgb", "_phenology", "_rice_extent"):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    return stem.strip("_") or "inference"


def _postgis_table_name_for_layer(layer_name: str, *, is_phenology: bool = False) -> str:
    if is_phenology:
        return _sanitize_table_name(layer_name)
    return _sanitize_table_name(f"{layer_name}_rice_classification")


def _resolve_postgis_table_name(
    layer_name: str,
    geoserver_table_name: Optional[str],
    *,
    is_phenology: bool = False,
) -> str:
    """Table written by upsert must match the table published to GeoServer."""
    derived = _postgis_table_name_for_layer(layer_name, is_phenology=is_phenology)
    if not geoserver_table_name:
        return derived
    candidate = _sanitize_table_name(geoserver_table_name)
    # Empty AOI slug in UI becomes "_rice_classification" -> "rice_classification".
    if candidate == "rice_classification" and not is_phenology:
        return derived
    if candidate == derived:
        return candidate
    logger.warning(
        "[publish_inference] geoserver_table_name=%r does not match derived table %r; using derived",
        geoserver_table_name,
        derived,
    )
    return derived


def _upsert_postgis(
    *,
    gdf: "gpd.GeoDataFrame",
    table_name: str,
    pipeline_id: Optional[str],
    date_str: str,
    layer_name: str,
    class_value: int,
    collection: Optional[str] = None,
    years: Optional[str] = None,
    months: Optional[str] = None,
) -> None:
    if engine is None:
        logger.warning("[publish_inference] database engine not configured; skipping PostGIS upsert")
        return

    if gdf.empty:
        logger.warning("[publish_inference] empty GeoDataFrame; skipping PostGIS upsert")
        return

    # Ensure EPSG:4326
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    elif str(gdf.crs).lower() not in ("epsg:4326", "epsg:4326+0"):
        gdf = gdf.to_crs("EPSG:4326")

    geom = gdf.geometry.unary_union
    if geom is None or geom.is_empty:
        logger.warning("[publish_inference] empty geometry after dissolve; skipping PostGIS upsert")
        return

    table = _sanitize_table_name(table_name)
    pid = str(pipeline_id or "unknown")
    pid_date = f"{pid}_{date_str}"

    create_sql = text(
        f"""
        CREATE TABLE IF NOT EXISTS public."{table}" (
            pipeline_id_date text PRIMARY KEY,
            layer_name text,
            collection text,
            years text,
            months text,
            date date,
            class integer,
            class_name text,
            created_at timestamptz DEFAULT now(),
            updated_at timestamptz DEFAULT now(),
            geom geometry(MultiPolygon, 4326)
        );
        """
    )
    upsert_sql = text(
        f"""
        INSERT INTO public."{table}" (pipeline_id_date, layer_name, collection, years, months, date, class, class_name, geom)
        VALUES (:pid_date, :layer_name, :collection, :years, :months, :date_val, :class_val, :class_name, ST_Multi(ST_GeomFromText(:wkt, 4326)))
        ON CONFLICT (pipeline_id_date)
        DO UPDATE SET
            layer_name = EXCLUDED.layer_name,
            collection = EXCLUDED.collection,
            years = EXCLUDED.years,
            months = EXCLUDED.months,
            date = EXCLUDED.date,
            class = EXCLUDED.class,
            class_name = EXCLUDED.class_name,
            geom = EXCLUDED.geom,
            updated_at = now();
        """
    )

    with engine.begin() as conn:
        conn.execute(create_sql)
        conn.execute(
            upsert_sql,
            {
                "pid_date": pid_date,
                "layer_name": str(layer_name),
                "collection": str(collection) if collection is not None else None,
                "years": str(years) if years is not None else None,
                "months": str(months) if months is not None else None,
                "date_val": date_str,
                "class_val": int(class_value),
                "class_name": "rice" if int(class_value) == 1 else "non rice",
                "wkt": geom.wkt,
            },
        )
    logger.info(f"[publish_inference] upserted PostGIS row: {table} {pid_date}")


def _upsert_postgis_phenology(
    *,
    gdf: "gpd.GeoDataFrame",
    table_name: str,
    pipeline_id: Optional[str],
    date_str: str,
    layer_name: str,
    collection: Optional[str] = None,
    years: Optional[str] = None,
    months: Optional[str] = None,
) -> None:
    """Upsert phenology polygons into a dedicated table (one row per polygon)."""
    if engine is None:
        logger.warning("[publish_inference] database engine not configured; skipping phenology PostGIS upsert")
        return

    if gdf.empty:
        logger.warning("[publish_inference] empty phenology GeoDataFrame; skipping PostGIS upsert")
        return

    if "class" not in gdf.columns:
        raise ValueError("Phenology GeoDataFrame missing required 'class' column")

    phen = gdf.copy()
    phen["class"] = phen["class"].astype(int)
    if "class_name" not in phen.columns:
        phen["class_name"] = phen["class"].map(PHENOLOGY_CLASS_NAMES).fillna("unknown")
    else:
        phen["class_name"] = phen["class_name"].astype(str)

    # Ensure EPSG:4326
    if phen.crs is None:
        phen = phen.set_crs("EPSG:4326")
    elif str(phen.crs).lower() not in ("epsg:4326", "epsg:4326+0"):
        phen = phen.to_crs("EPSG:4326")

    phen = phen[~phen.geometry.is_empty & phen.geometry.notna()].copy()
    if phen.empty:
        logger.warning("[publish_inference] empty phenology geometry after cleanup; skipping PostGIS upsert")
        return

    table = _sanitize_table_name(table_name)
    pid = str(pipeline_id or "unknown")
    pid_date = f"{pid}_{date_str}"

    create_sql = text(
        f"""
        CREATE TABLE IF NOT EXISTS public."{table}" (
            pipeline_id_date text NOT NULL,
            polygon_id integer NOT NULL,
            layer_name text,
            collection text,
            years text,
            months text,
            date date,
            class integer,
            class_name text,
            created_at timestamptz DEFAULT now(),
            updated_at timestamptz DEFAULT now(),
            geom geometry(MultiPolygon, 4326),
            PRIMARY KEY (pipeline_id_date, polygon_id)
        );
        CREATE INDEX IF NOT EXISTS "{table}_class_idx" ON public."{table}" (class);
        CREATE INDEX IF NOT EXISTS "{table}_date_idx" ON public."{table}" (date);
        CREATE INDEX IF NOT EXISTS "{table}_geom_idx" ON public."{table}" USING GIST (geom);
        """
    )
    delete_sql = text(f'DELETE FROM public."{table}" WHERE pipeline_id_date = :pid_date')
    insert_sql = text(
        f"""
        INSERT INTO public."{table}" (
            pipeline_id_date, polygon_id, layer_name, collection, years, months, date, class, class_name, geom
        )
        VALUES (
            :pid_date, :polygon_id, :layer_name, :collection, :years, :months, :date_val, :class_val, :class_name,
            ST_Multi(ST_GeomFromText(:wkt, 4326))
        );
        """
    )

    rows = []
    for i, row in enumerate(phen.itertuples(index=False), start=1):
        geom = getattr(row, "geometry", None)
        if geom is None or geom.is_empty:
            continue
        cls = int(getattr(row, "class", 0))
        cls_name = str(getattr(row, "class_name", PHENOLOGY_CLASS_NAMES.get(cls, "unknown")))
        rows.append(
            {
                "pid_date": pid_date,
                "polygon_id": i,
                "layer_name": str(layer_name),
                "collection": str(collection) if collection is not None else None,
                "years": str(years) if years is not None else None,
                "months": str(months) if months is not None else None,
                "date_val": date_str,
                "class_val": cls,
                "class_name": cls_name,
                "wkt": geom.wkt,
            }
        )

    if not rows:
        logger.warning("[publish_inference] no valid phenology polygons to upsert for %s", pid_date)
        return

    with engine.begin() as conn:
        conn.execute(create_sql)
        conn.execute(delete_sql, {"pid_date": pid_date})
        conn.execute(insert_sql, rows)
    logger.info(
        "[publish_inference] upserted phenology polygons: table=%s pipeline_id_date=%s rows=%s",
        table,
        pid_date,
        len(rows),
    )


def create_rice_style_sld() -> str:
    """Create default SLD style for published rice layers (forest green)."""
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
      <Title>Rice Layer Default Green</Title>
      <FeatureTypeStyle>
        <Rule>
          <Name>Default Green</Name>
          <PolygonSymbolizer>
            <Fill>
              <CssParameter name="fill">#228B22</CssParameter>
              <CssParameter name="fill-opacity">0.7</CssParameter>
            </Fill>
            <Stroke>
              <CssParameter name="stroke">#228B22</CssParameter>
              <CssParameter name="stroke-width">0.5</CssParameter>
            </Stroke>
          </PolygonSymbolizer>
        </Rule>
      </FeatureTypeStyle>
    </UserStyle>
  </NamedLayer>
</StyledLayerDescriptor>'''


def create_phenology_style_sld() -> str:
    """Create default SLD style for 5-stage rice phenology raster classes."""
    return '''<?xml version="1.0" encoding="UTF-8"?>
<StyledLayerDescriptor version="1.0.0" xmlns="http://www.opengis.net/sld"
  xmlns:ogc="http://www.opengis.net/ogc"
  xmlns:xlink="http://www.w3.org/1999/xlink"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xsi:schemaLocation="http://www.opengis.net/sld
    http://schemas.opengis.net/sld/1.0.0/StyledLayerDescriptor.xsd">
  <NamedLayer>
    <Name>rice_phenology_stages</Name>
    <UserStyle>
      <Title>Rice Phenology Stages</Title>
      <FeatureTypeStyle>
        <Rule>
          <RasterSymbolizer>
            <ColorMap type="values">
              <ColorMapEntry color="#000000" quantity="0" label="non-rice or nodata" opacity="0.0"/>
              <ColorMapEntry color="#2D7FF9" quantity="1" label="flooded" opacity="0.9"/>
              <ColorMapEntry color="#22C55E" quantity="2" label="vegetative" opacity="0.9"/>
              <ColorMapEntry color="#84CC16" quantity="3" label="generative" opacity="0.9"/>
              <ColorMapEntry color="#F59E0B" quantity="4" label="harvest" opacity="0.9"/>
              <ColorMapEntry color="#A16207" quantity="5" label="fallow" opacity="0.9"/>
            </ColorMap>
          </RasterSymbolizer>
        </Rule>
      </FeatureTypeStyle>
    </UserStyle>
  </NamedLayer>
</StyledLayerDescriptor>'''


def create_phenology_vector_style_sld() -> str:
    """Create polygon style for 5-stage rice phenology vectors."""
    return '''<?xml version="1.0" encoding="UTF-8"?>
<StyledLayerDescriptor version="1.0.0" xmlns="http://www.opengis.net/sld"
  xmlns:ogc="http://www.opengis.net/ogc"
  xmlns:xlink="http://www.w3.org/1999/xlink"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xsi:schemaLocation="http://www.opengis.net/sld
    http://schemas.opengis.net/sld/1.0.0/StyledLayerDescriptor.xsd">
  <NamedLayer>
    <Name>rice_phenology_stages_vector</Name>
    <UserStyle>
      <Title>Rice Phenology Stages (Vector)</Title>
      <FeatureTypeStyle>
        <Rule>
          <Name>flooded</Name>
          <ogc:Filter><ogc:PropertyIsEqualTo><ogc:PropertyName>class</ogc:PropertyName><ogc:Literal>1</ogc:Literal></ogc:PropertyIsEqualTo></ogc:Filter>
          <PolygonSymbolizer><Fill><CssParameter name="fill">#2D7FF9</CssParameter><CssParameter name="fill-opacity">0.85</CssParameter></Fill><Stroke><CssParameter name="stroke">#1E40AF</CssParameter><CssParameter name="stroke-width">0.2</CssParameter></Stroke></PolygonSymbolizer>
        </Rule>
        <Rule>
          <Name>vegetative</Name>
          <ogc:Filter><ogc:PropertyIsEqualTo><ogc:PropertyName>class</ogc:PropertyName><ogc:Literal>2</ogc:Literal></ogc:PropertyIsEqualTo></ogc:Filter>
          <PolygonSymbolizer><Fill><CssParameter name="fill">#22C55E</CssParameter><CssParameter name="fill-opacity">0.85</CssParameter></Fill><Stroke><CssParameter name="stroke">#166534</CssParameter><CssParameter name="stroke-width">0.2</CssParameter></Stroke></PolygonSymbolizer>
        </Rule>
        <Rule>
          <Name>generative</Name>
          <ogc:Filter><ogc:PropertyIsEqualTo><ogc:PropertyName>class</ogc:PropertyName><ogc:Literal>3</ogc:Literal></ogc:PropertyIsEqualTo></ogc:Filter>
          <PolygonSymbolizer><Fill><CssParameter name="fill">#84CC16</CssParameter><CssParameter name="fill-opacity">0.85</CssParameter></Fill><Stroke><CssParameter name="stroke">#3F6212</CssParameter><CssParameter name="stroke-width">0.2</CssParameter></Stroke></PolygonSymbolizer>
        </Rule>
        <Rule>
          <Name>harvest</Name>
          <ogc:Filter><ogc:PropertyIsEqualTo><ogc:PropertyName>class</ogc:PropertyName><ogc:Literal>4</ogc:Literal></ogc:PropertyIsEqualTo></ogc:Filter>
          <PolygonSymbolizer><Fill><CssParameter name="fill">#F59E0B</CssParameter><CssParameter name="fill-opacity">0.85</CssParameter></Fill><Stroke><CssParameter name="stroke">#92400E</CssParameter><CssParameter name="stroke-width">0.2</CssParameter></Stroke></PolygonSymbolizer>
        </Rule>
        <Rule>
          <Name>fallow</Name>
          <ogc:Filter><ogc:PropertyIsEqualTo><ogc:PropertyName>class</ogc:PropertyName><ogc:Literal>5</ogc:Literal></ogc:PropertyIsEqualTo></ogc:Filter>
          <PolygonSymbolizer><Fill><CssParameter name="fill">#A16207</CssParameter><CssParameter name="fill-opacity">0.85</CssParameter></Fill><Stroke><CssParameter name="stroke">#78350F</CssParameter><CssParameter name="stroke-width">0.2</CssParameter></Stroke></PolygonSymbolizer>
        </Rule>
      </FeatureTypeStyle>
    </UserStyle>
  </NamedLayer>
</StyledLayerDescriptor>'''


def _resolve_raster_style(
    *,
    tif_path: Path,
    layer_name: str,
    style_profile: Optional[str],
) -> tuple[Optional[str], Optional[str]]:
    profile = str(style_profile or "").strip().lower()
    is_phenology = (
        profile in {"phenology", "phenology_stages"}
        or "_phenology_" in str(tif_path.name).lower()
    )
    if is_phenology:
        return (f"{_sanitize_table_name(layer_name)}_phenology_stages", create_phenology_style_sld())
    return (None, None)


def _is_phenology_profile(*, tif_path: Path, style_profile: Optional[str]) -> bool:
    profile = str(style_profile or "").strip().lower()
    return profile in {"phenology", "phenology_stages"} or "_phenology_" in str(tif_path.name).lower()


def _publish_postgis_table(
    *,
    geoserver_client: Optional[GeoServerClient],
    layer_name: str,
    geoserver_store_name: Optional[str],
    geoserver_schema: str,
    geoserver_table_name: Optional[str],
    is_phenology_profile: bool,
) -> bool:
    """Publish a PostGIS table to GeoServer as a vector layer."""
    if geoserver_client is None:
        logger.error("GeoServer client is unavailable for PostGIS publish")
        return False

    table_name = _resolve_postgis_table_name(
        layer_name,
        geoserver_table_name,
        is_phenology=is_phenology_profile,
    )
    native_table_name = table_name
    store_name = _sanitize_store_name(
        geoserver_store_name
        or os.environ.get("GEOSERVER_STORE_NAME")
        or settings.GEOSERVER_STORE_NAME
        or "inference_store"
    )
    db_url = os.environ.get("DATABASE_URL") or settings.DATABASE_URL
    if not db_url:
        logger.error("GeoServer PostGIS publish skipped (DATABASE_URL is missing)")
        return False

    logger.info(
        "Publishing PostGIS table '%s' via store '%s' (layer stem '%s')",
        native_table_name,
        store_name,
        layer_name,
    )

    if not geoserver_client.create_postgis_datastore(store_name, db_url, schema=geoserver_schema):
        logger.error("GeoServer PostGIS datastore creation failed for store '%s'", store_name)
        return False

    if is_phenology_profile:
        style_name = f"{native_table_name}_phenology_stages"
        sld_content = create_phenology_vector_style_sld()
    else:
        style_name = f"{native_table_name}_default_green"
        sld_content = create_rice_style_sld()
    style_name = _ensure_layer_style(geoserver_client, style_name, sld_content)

    ok = bool(
        geoserver_client.publish_vector_layer(
            layer_name=native_table_name,
            store_name=store_name,
            style_name=style_name,
            native_name=native_table_name,
        )
    )
    if not ok:
        logger.error(
            "GeoServer PostGIS publish failed for table '%s' in store '%s'",
            native_table_name,
            store_name,
        )
    return ok


def _ensure_layer_style(
    geoserver_client: GeoServerClient,
    style_name: str,
    sld_content: str,
) -> Optional[str]:
    """Ensure style exists; fallback to shared default when needed."""
    if geoserver_client.create_style(style_name, sld_content):
        return style_name

    fallback_style_name = "rice_default_green"
    if style_name != fallback_style_name and geoserver_client.create_style(
        fallback_style_name, sld_content
    ):
        logger.warning(
            "Per-layer style '%s' unavailable; using fallback '%s'",
            style_name,
            fallback_style_name,
        )
        return fallback_style_name

    logger.warning(
        "Unable to ensure GeoServer style. Publishing without explicit style assignment: %s",
        style_name,
    )
    return None


def publish_tif_as_raster(tif_path: Path, layer_name: str, 
                          geoserver_client: GeoServerClient,
                          store_name: Optional[str] = None,
                          style_profile: Optional[str] = None) -> bool:
    """Publish TIF file directly as raster layer in GeoServer"""
    try:
        # Ensure workspace exists
        if not geoserver_client.create_workspace():
            raise RuntimeError("Unable to ensure GeoServer workspace before raster publish")
        
        # Use configured global store name for GeoServer publish initialization.
        store_name = (
            store_name
            or os.environ.get("GEOSERVER_STORE_NAME")
            or settings.GEOSERVER_STORE_NAME
            or "inference_store"
        )
        store_path = str(tif_path)
        if not geoserver_client.create_datastore(store_name, store_type="coverage", path=store_path):
            raise RuntimeError(
                f"Unable to create/resolve coverage store '{store_name}' for raster '{tif_path}'"
            )

        style_name = None
        style_candidate, sld_content = _resolve_raster_style(
            tif_path=tif_path,
            layer_name=layer_name,
            style_profile=style_profile,
        )
        if style_candidate and sld_content:
            style_name = _ensure_layer_style(geoserver_client, style_candidate, sld_content)
        
        # Publish raster layer (coverage) - specify the TIF filename
        # Note: GeoServer will look for the file in the store path
        success = geoserver_client.publish_raster_layer(layer_name, store_name, style_name=style_name)
        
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
    geoserver_data_root: Optional[str] = None,
    pipeline_id: Optional[str] = None,
    date_str: Optional[str] = None,
    postgis_upsert: bool = True,
    postgis_only: bool = False,
    collection: Optional[str] = None,
    years: Optional[str] = None,
    months: Optional[str] = None,
    geoserver_store_name: Optional[str] = None,
    style_profile: Optional[str] = None,
    geoserver_schema: str = "public",
    geoserver_table_name: Optional[str] = None,
) -> PublishResult:
    """Convert TIF to vector and publish as vector layer in GeoServer"""
    try:
        is_phenology_profile = _is_phenology_profile(tif_path=tif_path, style_profile=style_profile)

        # Convert TIF to vector polygons
        # Phenology path now publishes from PostGIS; keep vectors in-memory unless explicitly needed.
        output_shp = None if (postgis_only or (is_phenology_profile and postgis_upsert)) else (output_dir / f"{layer_name}.shp")

        gdf = (
            polygonize_phenology_tif(tif_path, output_shp)
            if is_phenology_profile
            else polygonize_tif(tif_path, output_shp, class_value)
        )
        if gdf is None:
            logger.warning(f"Skipping vector publish; no matching pixels in {tif_path}")
            return "skipped_no_pixels"
        if is_phenology_profile:
            dt = date_str
            if not dt:
                ts = datetime.utcfromtimestamp(tif_path.stat().st_mtime)
                dt = ts.strftime("%Y-%m-%d")
            _upsert_postgis_phenology(
                gdf=gdf,
                table_name=layer_name,
                pipeline_id=pipeline_id,
                date_str=dt,
                layer_name=layer_name,
                collection=collection,
                years=years,
                months=months,
            )
        elif postgis_upsert:
            dt = date_str
            if not dt:
                ts = datetime.utcfromtimestamp(tif_path.stat().st_mtime)
                dt = ts.strftime("%Y-%m-%d")
            table_name = _resolve_postgis_table_name(
                layer_name,
                geoserver_table_name,
                is_phenology=False,
            )
            _upsert_postgis(
                gdf=gdf,
                table_name=table_name,
                pipeline_id=pipeline_id,
                date_str=dt,
                layer_name=layer_name,
                class_value=class_value,
                collection=collection,
                years=years,
                months=months,
            )
        
        if postgis_only:
            return "published"

        if is_phenology_profile and postgis_upsert:
            # For phenology, prefer publishing the PostGIS table instead of transient shapefile stores.
            geoserver_publish_ok = _publish_postgis_table(
                geoserver_client=geoserver_client,
                layer_name=layer_name,
                geoserver_store_name=geoserver_store_name,
                geoserver_schema=geoserver_schema,
                geoserver_table_name=geoserver_table_name,
                is_phenology_profile=True,
            )
            return "published" if geoserver_publish_ok else "failed"

        try:
            # Ensure workspace exists
            geoserver_client.create_workspace()
            
            # Create data store pointing to the shapefile itself (GeoServer expects a .shp URL).
            # For file-based stores, default to per-layer store names to avoid stale file bindings.
            resolved_store_name = (
                geoserver_store_name
                or os.environ.get("GEOSERVER_STORE_NAME")
                or settings.GEOSERVER_STORE_NAME
            )
            if is_phenology_profile:
                # Phenology shapefiles are per-run/per-layer outputs; using a shared file datastore
                # can leave stale native mappings in GeoServer. Force a dedicated store.
                resolved_store_name = None
            store_name = resolved_store_name or f"{_sanitize_table_name(layer_name)}_store"
            store_path = str(output_shp)
            if geoserver_data_root:
                try:
                    rel = output_shp.resolve().relative_to(Path(settings.BALI_BASE_DIR).resolve())
                    store_path = str(Path(geoserver_data_root) / rel)
                except Exception:
                    pass
            store_ok = geoserver_client.create_datastore(
                store_name,
                store_type="file",
                path=store_path,
                replace_existing=is_phenology_profile,
            )
            if not store_ok:
                # Retry once with a deterministic per-layer store name to avoid stale/broken stores.
                fallback_store_name = f"{_sanitize_table_name(layer_name)}_store"
                if fallback_store_name != store_name:
                    logger.warning(
                        "GeoServer datastore '%s' unavailable; retrying with fallback '%s'",
                        store_name,
                        fallback_store_name,
                    )
                    store_name = fallback_store_name
                    store_ok = geoserver_client.create_datastore(
                        store_name,
                        store_type="file",
                        path=store_path,
                        replace_existing=True,
                    )
            if not store_ok:
                logger.error(
                    "GeoServer datastore creation failed for layer '%s' (store=%s, path=%s)",
                    layer_name,
                    store_name,
                    store_path,
                )
                return "failed"
            
            # Create and apply style
            if is_phenology_profile:
                style_name = f"{_sanitize_table_name(layer_name)}_phenology_stages"
                sld_content = create_phenology_vector_style_sld()
            else:
                style_name = f"{_sanitize_table_name(layer_name)}_default_green"
                sld_content = create_rice_style_sld()
            style_name = _ensure_layer_style(geoserver_client, style_name, sld_content)
            
            # Publish vector layer
            success = geoserver_client.publish_vector_layer(
                layer_name=layer_name,
                store_name=store_name,
                style_name=style_name,
                native_name=layer_name,
            )
            if not success:
                # If a shared/configured store was used, retry with a per-layer store name.
                # This recovers from stale store bindings that can leave resources available
                # but fail actual layer publication.
                retry_store_name = f"{_sanitize_table_name(layer_name)}_store"
                if retry_store_name != store_name:
                    logger.warning(
                        "GeoServer layer publish failed on store '%s'; retrying with '%s'",
                        store_name,
                        retry_store_name,
                    )
                    retry_store_ok = geoserver_client.create_datastore(
                        retry_store_name,
                        store_type="file",
                        path=store_path,
                        replace_existing=True,
                    )
                    if retry_store_ok:
                        success = geoserver_client.publish_vector_layer(
                            layer_name=layer_name,
                            store_name=retry_store_name,
                            style_name=style_name,
                            native_name=layer_name,
                        )
                    else:
                        logger.error(
                            "Retry datastore creation failed for layer '%s' (store=%s, path=%s)",
                            layer_name,
                            retry_store_name,
                            store_path,
                        )
            
            if success:
                logger.info(f"Published vector layer '{layer_name}' from {tif_path}")
                return "published"
            return "failed"
        except Exception as e:
            if postgis_upsert:
                logger.warning(
                    f"GeoServer publish failed for {layer_name}, but PostGIS upsert succeeded: {e}"
                )
                return "published"
            raise
        
    except Exception as e:
        logger.error(f"Failed to publish vector layer: {e}")
        return "failed"


def process_inference_results(
    input_dir: Path,
    output_format: str = "postgis",  # "vector", "raster", or "postgis"
    output_dir: Optional[Path] = None,
    class_value: int = 1,
    pattern: str = "*_class_xgb.tif",
    geoserver_data_root: Optional[str] = None,
    pipeline_id: Optional[str] = None,
    date_str: Optional[str] = None,
    postgis_upsert: bool = True,
    postgis_only: bool = False,
    collection: Optional[str] = None,
    years: Optional[str] = None,
    months: Optional[str] = None,
    geoserver_postgis_publish: bool = False,
    geoserver_store_name: Optional[str] = None,
    geoserver_table_name: Optional[str] = None,
    geoserver_schema: str = "public",
    geoserver_style_profile: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Process all inference TIF files and publish to GeoServer.
    
    Args:
        input_dir: Directory containing inference TIF files
        output_format: "vector", "raster", or "postgis"
        output_dir: Directory for output shapefiles (if vector)
        class_value: Class value to extract (1 = rice)
        pattern: File pattern to match
        geoserver_data_root: Optional GeoServer-visible data root
        pipeline_id: Optional pipeline identifier for PostGIS upsert key
        date_str: Optional date override for PostGIS upsert key
        postgis_upsert: Whether to upsert results into PostGIS
        collection: Optional collection name
        years: Optional years label
        months: Optional months label
        geoserver_postgis_publish: Publish PostGIS table to GeoServer after upsert
        geoserver_store_name: GeoServer datastore name for PostGIS
        geoserver_table_name: PostGIS table name to publish
        geoserver_schema: PostGIS schema (default public)
    
    Returns:
        Dictionary with processing results
    """
    results = {
        "processed": [],
        "failed": [],
        "skipped": [],
        "total": 0
    }
    
    # Initialize GeoServer client when a GeoServer publish is required.
    # In postgis-only mode we still need this client if geoserver_postgis_publish is enabled.
    should_init_geoserver_client = output_format != "postgis" or bool(geoserver_postgis_publish)
    geoserver_client = GeoServerClient() if should_init_geoserver_client else None
    geoserver_data_root = geoserver_data_root or os.environ.get("GEOSERVER_DATA_ROOT")
    
    # Find all matching TIF files
    tif_files = list(input_dir.glob(pattern))
    results["total"] = len(tif_files)
    
    logger.info(f"Found {len(tif_files)} inference files to process")
    
    for tif_path in tif_files:
        layer_name = _layer_name_from_tif(tif_path)
        is_phenology_profile = _is_phenology_profile(
            tif_path=tif_path,
            style_profile=geoserver_style_profile,
        )
        resolved_table_name = _resolve_postgis_table_name(
            layer_name,
            geoserver_table_name,
            is_phenology=is_phenology_profile,
        )
        
        try:
            if output_format in ("vector", "postgis"):
                if output_dir is None:
                    output_dir = input_dir / "vectors"
                
                outcome = publish_tif_as_vector(
                    tif_path,
                    layer_name,
                    geoserver_client,
                    output_dir,
                    class_value,
                    geoserver_data_root,
                    pipeline_id,
                    date_str,
                    postgis_upsert,
                    output_format == "postgis",
                    collection,
                    years,
                    months,
                    geoserver_store_name,
                    geoserver_style_profile,
                    geoserver_schema,
                    resolved_table_name,
                )
                should_publish_postgis = bool(geoserver_postgis_publish)
                if should_publish_postgis:
                    geoserver_publish_ok = _publish_postgis_table(
                        geoserver_client=geoserver_client,
                        layer_name=layer_name,
                        geoserver_store_name=geoserver_store_name,
                        geoserver_schema=geoserver_schema,
                        geoserver_table_name=resolved_table_name,
                        is_phenology_profile=is_phenology_profile,
                    )
                    if geoserver_publish_ok:
                        outcome = "published"
                    elif output_format == "postgis":
                        outcome = "failed"
            else:  # raster
                success = publish_tif_as_raster(
                    tif_path,
                    layer_name,
                    geoserver_client,
                    geoserver_store_name,
                    geoserver_style_profile,
                )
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
        pattern=args.pattern,
        geoserver_data_root=os.environ.get("GEOSERVER_DATA_ROOT"),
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
