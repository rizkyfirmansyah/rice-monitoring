"""Pipeline step to convert inference TIF files to GeoServer layers"""
import ast
import calendar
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

# Human-readable labels written to PostGIS / GeoServer attribute tables (Step 5).
COLLECTION_DISPLAY_LABELS: Dict[str, str] = {
    "s1": "Sentinel-1 (SAR)",
    "S1": "Sentinel-1 (SAR)",
    "hlss30": "HLS Sentinel-30",
    "HLSS30": "HLS Sentinel-30",
    "hlsl30": "HLS Landsat-30",
    "HLSL30": "HLS Landsat-30",
    "s2": "Sentinel-2",
    "S2": "Sentinel-2",
    "eco_l2t_stars": "ECOSTRESS",
    "ECO_L2T_STARS": "ECOSTRESS",
}

_MONTH_NAME_TO_NUM: Dict[str, int] = {
    calendar.month_name[i].lower(): i for i in range(1, 13)
}
_MONTH_ABBR_TO_NUM: Dict[str, int] = {
    calendar.month_abbr[i].lower(): i for i in range(1, 13)
}


def _parse_listish(value: Any) -> List[str]:
    """Normalize list / bracketed-string / comma-separated values into tokens."""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(x).strip() for x in value if str(x).strip()]
    text_val = str(value).strip()
    if not text_val or text_val.lower() in {"none", "null", "nan"}:
        return []
    if (text_val.startswith("[") and text_val.endswith("]")) or (
        text_val.startswith("(") and text_val.endswith(")")
    ):
        try:
            parsed = ast.literal_eval(text_val)
            if isinstance(parsed, (list, tuple, set)):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except (ValueError, SyntaxError, TypeError, MemoryError):
            pass
    return [p.strip().strip("'\"") for p in text_val.split(",") if p.strip().strip("'\"")]


def _collection_token_label(token: str) -> str:
    key = str(token or "").strip()
    if not key:
        return key
    return (
        COLLECTION_DISPLAY_LABELS.get(key)
        or COLLECTION_DISPLAY_LABELS.get(key.upper())
        or COLLECTION_DISPLAY_LABELS.get(key.lower())
        or key
    )


def format_collection_attr(value: Any) -> Optional[str]:
    """e.g. ['s1','HLSS30','HLSL30'] → 'Sentinel-1 (SAR), HLS Sentinel-30, HLS Landsat-30'"""
    tokens = _parse_listish(value)
    if not tokens:
        return None
    labels: List[str] = []
    seen: set[str] = set()
    for token in tokens:
        label = _collection_token_label(token)
        if label and label not in seen:
            seen.add(label)
            labels.append(label)
    return ", ".join(labels) if labels else None


def format_years_attr(value: Any) -> Optional[str]:
    """e.g. [2023, 2026] → '2023, 2026'"""
    years: List[str] = []
    seen: set[str] = set()
    for token in _parse_listish(value):
        for y in re.findall(r"\d{4}", token):
            if y not in seen:
                seen.add(y)
                years.append(y)
    return ", ".join(years) if years else None


def _month_token_to_name(token: str) -> Optional[str]:
    raw = str(token or "").strip()
    if not raw:
        return None
    if re.fullmatch(r"\d{1,2}", raw):
        month_num = int(raw)
        if 1 <= month_num <= 12:
            return calendar.month_name[month_num]
        return None
    low = raw.lower()
    if low in _MONTH_NAME_TO_NUM:
        return calendar.month_name[_MONTH_NAME_TO_NUM[low]]
    if low in _MONTH_ABBR_TO_NUM:
        return calendar.month_name[_MONTH_ABBR_TO_NUM[low]]
    # Bracket leftovers like "1" already handled; ignore unknown tokens.
    digits = re.findall(r"\d{1,2}", raw)
    if len(digits) == 1:
        month_num = int(digits[0])
        if 1 <= month_num <= 12:
            return calendar.month_name[month_num]
    return None


def format_months_attr(value: Any) -> Optional[str]:
    """e.g. [1, 2, 3, 4, 5] → 'January, February, March, April, May'"""
    names: List[str] = []
    seen: set[str] = set()
    for token in _parse_listish(value):
        name = _month_token_to_name(token)
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return ", ".join(names) if names else None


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


def _ym_period_suffix(
    years: Optional[str] = None,
    months: Optional[str] = None,
    date_str: Optional[str] = None,
) -> str:
    """
    Build a '_YYYYMM' suffix used to version GeoServer layers / PostGIS tables.

    Preference order:
      1) years + months from pipeline config (max year, max month)
      2) date_str (YYYY-MM-DD / YYYYMMDD / YYYY-MM)
      3) current UTC year-month
    """
    year: Optional[int] = None
    month: Optional[int] = None

    if years is not None:
        year_vals = [int(x) for x in re.findall(r"\d{4}", str(years))]
        if year_vals:
            year = max(year_vals)

    if months is not None:
        month_vals = [int(x) for x in re.findall(r"\d+", str(months))]
        month_vals = [m for m in month_vals if 1 <= m <= 12]
        if month_vals:
            month = max(month_vals)

    if (year is None or month is None) and date_str:
        raw = str(date_str).strip()
        m = re.match(r"^(\d{4})-(\d{2})(?:-\d{2})?", raw)
        if not m:
            m = re.match(r"^(\d{4})(\d{2})(?:\d{2})?", raw)
        if m:
            year = year or int(m.group(1))
            month = month or int(m.group(2))

    if year is None or month is None:
        now = datetime.utcnow()
        year = year or int(now.year)
        month = month or int(now.month)

    if not (1 <= int(month) <= 12):
        month = int(datetime.utcnow().month)

    return f"_{int(year):04d}{int(month):02d}"


def _append_period_suffix(name: str, period_suffix: str) -> str:
    """Append '_YYYYMM' once (no-op if already present)."""
    base = _sanitize_table_name(name)
    suffix = str(period_suffix or "").strip()
    if not suffix:
        return base
    if not suffix.startswith("_"):
        suffix = f"_{suffix}"
    suffix = _sanitize_table_name(suffix)
    if not suffix:
        return base
    if re.search(r"_\d{6}$", base) or base.endswith(f"_{suffix}"):
        return base
    return _sanitize_table_name(f"{base}_{suffix}")


def _layer_name_from_tif(tif_path: Path) -> str:
    stem = tif_path.stem
    for suffix in ("_class_xgb", "_phenology", "_rice_extent"):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    return stem.strip("_") or "inference"


def _postgis_table_name_for_layer(
    layer_name: str,
    *,
    is_phenology: bool = False,
    period_suffix: str = "",
) -> str:
    if is_phenology:
        base = _sanitize_table_name(layer_name)
    else:
        base = _sanitize_table_name(f"{layer_name}_rice_classification")
    return _append_period_suffix(base, period_suffix)


def _resolve_postgis_table_name(
    layer_name: str,
    geoserver_table_name: Optional[str],
    *,
    is_phenology: bool = False,
    period_suffix: str = "",
) -> str:
    """Table written by upsert must match the table published to GeoServer."""
    derived = _postgis_table_name_for_layer(
        layer_name,
        is_phenology=is_phenology,
        period_suffix=period_suffix,
    )
    if not geoserver_table_name:
        return derived
    candidate = _append_period_suffix(
        _sanitize_table_name(geoserver_table_name),
        period_suffix,
    )
    # Empty AOI slug in UI becomes "_rice_classification" -> "rice_classification".
    bare = re.sub(r"_\d{6}$", "", candidate)
    if bare == "rice_classification" and not is_phenology:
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
) -> bool:
    if engine is None:
        logger.warning("[publish_inference] database engine not configured; skipping PostGIS upsert")
        return False

    if gdf.empty:
        logger.warning("[publish_inference] empty GeoDataFrame; skipping PostGIS upsert")
        return False

    # Ensure EPSG:4326
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    elif str(gdf.crs).lower() not in ("epsg:4326", "epsg:4326+0"):
        gdf = gdf.to_crs("EPSG:4326")

    geom = gdf.geometry.unary_union
    if geom is None or geom.is_empty:
        logger.warning("[publish_inference] empty geometry after dissolve; skipping PostGIS upsert")
        return False

    # Repair mildly invalid geometries that otherwise break ST_GeomFromText.
    try:
        if hasattr(geom, "is_valid") and not geom.is_valid:
            geom = geom.buffer(0)
    except Exception as repair_exc:
        logger.warning("[publish_inference] geometry repair failed: %s", repair_exc)

    if geom is None or geom.is_empty:
        logger.warning("[publish_inference] geometry empty after repair; skipping PostGIS upsert")
        return False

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
                "collection": format_collection_attr(collection),
                "years": format_years_attr(years),
                "months": format_months_attr(months),
                "date_val": date_str,
                "class_val": int(class_value),
                "class_name": "rice" if int(class_value) == 1 else "non rice",
                "wkt": geom.wkt,
            },
        )
    logger.info(f"[publish_inference] upserted PostGIS row: {table} {pid_date}")
    return True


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
                "collection": format_collection_attr(collection),
                "years": format_years_attr(years),
                "months": format_months_attr(months),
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
    period_suffix: str = "",
) -> bool:
    """Publish a PostGIS table to GeoServer as a vector layer."""
    if geoserver_client is None:
        logger.error("GeoServer client is unavailable for PostGIS publish")
        return False

    table_name = _resolve_postgis_table_name(
        layer_name,
        geoserver_table_name,
        is_phenology=is_phenology_profile,
        period_suffix=period_suffix,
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
    period_suffix: str = "",
) -> PublishResult:
    """Convert TIF to vector and publish as vector layer in GeoServer"""
    try:
        is_phenology_profile = _is_phenology_profile(tif_path=tif_path, style_profile=style_profile)
        period_suffix = period_suffix or _ym_period_suffix(years=years, months=months, date_str=date_str)
        published_layer_name = _append_period_suffix(
            _postgis_table_name_for_layer(layer_name, is_phenology=is_phenology_profile)
            if (postgis_only or (is_phenology_profile and postgis_upsert))
            else layer_name,
            period_suffix,
        )

        # Convert TIF to vector polygons
        # Phenology path now publishes from PostGIS; keep vectors in-memory unless explicitly needed.
        output_shp = None if (postgis_only or (is_phenology_profile and postgis_upsert)) else (output_dir / f"{published_layer_name}.shp")

        gdf = (
            polygonize_phenology_tif(tif_path, output_shp)
            if is_phenology_profile
            else polygonize_tif(tif_path, output_shp, class_value)
        )
        if gdf is None or getattr(gdf, "empty", False):
            logger.warning(f"Skipping vector publish; no matching pixels in {tif_path}")
            return "skipped_no_pixels"
        if is_phenology_profile:
            dt = date_str
            if not dt:
                ts = datetime.utcfromtimestamp(tif_path.stat().st_mtime)
                dt = ts.strftime("%Y-%m-%d")
            table_name = _resolve_postgis_table_name(
                layer_name,
                geoserver_table_name,
                is_phenology=True,
                period_suffix=period_suffix,
            )
            _upsert_postgis_phenology(
                gdf=gdf,
                table_name=table_name,
                pipeline_id=pipeline_id,
                date_str=dt,
                layer_name=published_layer_name,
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
                period_suffix=period_suffix,
            )
            # Avoid marking success when dissolve yields empty geometry — GeoServer publish
            # would then fail looking for a missing/empty PostGIS table.
            geom_probe = gdf.geometry
            if geom_probe is None or geom_probe.is_empty.all():
                logger.warning(
                    "Skipping vector publish; empty geometry after polygonize for %s",
                    tif_path,
                )
                return "skipped_no_pixels"
            upserted = _upsert_postgis(
                gdf=gdf,
                table_name=table_name,
                pipeline_id=pipeline_id,
                date_str=dt,
                layer_name=published_layer_name,
                class_value=class_value,
                collection=collection,
                years=years,
                months=months,
            )
            if not upserted:
                logger.warning(
                    "Skipping GeoServer publish for %s; PostGIS upsert produced no row",
                    tif_path,
                )
                return "skipped_no_pixels"
        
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
                period_suffix=period_suffix,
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
            store_name = resolved_store_name or f"{_sanitize_table_name(published_layer_name)}_store"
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
                fallback_store_name = f"{_sanitize_table_name(published_layer_name)}_store"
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
                    published_layer_name,
                    store_name,
                    store_path,
                )
                return "failed"
            
            # Create and apply style
            if is_phenology_profile:
                style_name = f"{_sanitize_table_name(published_layer_name)}_phenology_stages"
                sld_content = create_phenology_vector_style_sld()
            else:
                style_name = f"{_sanitize_table_name(published_layer_name)}_default_green"
                sld_content = create_rice_style_sld()
            style_name = _ensure_layer_style(geoserver_client, style_name, sld_content)
            
            # Publish vector layer
            success = geoserver_client.publish_vector_layer(
                layer_name=published_layer_name,
                store_name=store_name,
                style_name=style_name,
                native_name=published_layer_name,
            )
            if not success:
                # If a shared/configured store was used, retry with a per-layer store name.
                # This recovers from stale store bindings that can leave resources available
                # but fail actual layer publication.
                retry_store_name = f"{_sanitize_table_name(published_layer_name)}_store"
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
                            layer_name=published_layer_name,
                            store_name=retry_store_name,
                            style_name=style_name,
                            native_name=published_layer_name,
                        )
                    else:
                        logger.error(
                            "Retry datastore creation failed for layer '%s' (store=%s, path=%s)",
                            published_layer_name,
                            retry_store_name,
                            store_path,
                        )
            
            if success:
                logger.info(f"Published vector layer '{published_layer_name}' from {tif_path}")
                return "published"
            return "failed"
        except Exception as e:
            if postgis_upsert:
                logger.warning(
                    f"GeoServer publish failed for {published_layer_name}, but PostGIS upsert succeeded: {e}"
                )
                return "published"
            raise
        
    except Exception as e:
        logger.error(f"Failed to publish vector layer '{layer_name}' from {tif_path}: {e}", exc_info=True)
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
        "failed_details": [],
        "published_layers": [],
        "total": 0,
        "period_suffix": None,
    }
    
    # Initialize GeoServer client when a GeoServer publish is required.
    # In postgis-only mode we still need this client if geoserver_postgis_publish is enabled.
    should_init_geoserver_client = output_format != "postgis" or bool(geoserver_postgis_publish)
    geoserver_client = GeoServerClient() if should_init_geoserver_client else None
    geoserver_data_root = geoserver_data_root or os.environ.get("GEOSERVER_DATA_ROOT")
    period_suffix = _ym_period_suffix(years=years, months=months, date_str=date_str)
    results["period_suffix"] = period_suffix
    
    # Find all matching TIF files
    tif_files = list(input_dir.glob(pattern))
    results["total"] = len(tif_files)
    
    logger.info(
        "Found %s inference files to process (period=%s, format=%s)",
        len(tif_files),
        period_suffix.lstrip("_") or "none",
        output_format,
    )
    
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
            period_suffix=period_suffix,
        )
        logger.info(
            "Processing %s -> layer/table '%s'",
            tif_path.name,
            resolved_table_name,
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
                    period_suffix,
                )
                should_publish_postgis = bool(geoserver_postgis_publish) and outcome == "published"
                if should_publish_postgis:
                    geoserver_publish_ok = _publish_postgis_table(
                        geoserver_client=geoserver_client,
                        layer_name=layer_name,
                        geoserver_store_name=geoserver_store_name,
                        geoserver_schema=geoserver_schema,
                        geoserver_table_name=resolved_table_name,
                        is_phenology_profile=is_phenology_profile,
                        period_suffix=period_suffix,
                    )
                    if geoserver_publish_ok:
                        outcome = "published"
                        results["published_layers"].append(resolved_table_name)
                    elif output_format == "postgis":
                        outcome = "failed"
                        logger.error(
                            "PostGIS upsert succeeded for '%s' but GeoServer publish failed",
                            resolved_table_name,
                        )
                        results["failed_details"].append(
                            {
                                "file": str(tif_path),
                                "layer": resolved_table_name,
                                "error": "GeoServer PostGIS publish failed after upsert",
                            }
                        )
                elif outcome == "published":
                    results["published_layers"].append(resolved_table_name)
            else:  # raster
                raster_layer_name = _append_period_suffix(layer_name, period_suffix)
                success = publish_tif_as_raster(
                    tif_path,
                    raster_layer_name,
                    geoserver_client,
                    geoserver_store_name,
                    geoserver_style_profile,
                )
                outcome = "published" if success else "failed"
                if success:
                    results["published_layers"].append(raster_layer_name)
            
            if outcome == "published":
                results["processed"].append(str(tif_path))
            elif outcome == "skipped_no_pixels":
                results["skipped"].append(str(tif_path))
            else:
                results["failed"].append(str(tif_path))
                if not any(d.get("file") == str(tif_path) for d in results["failed_details"]):
                    results["failed_details"].append(
                        {
                            "file": str(tif_path),
                            "layer": resolved_table_name,
                            "error": f"publish outcome={outcome}",
                        }
                    )
                
        except Exception as e:
            logger.error(f"Error processing {tif_path}: {e}", exc_info=True)
            results["failed"].append(str(tif_path))
            results["failed_details"].append(
                {
                    "file": str(tif_path),
                    "layer": resolved_table_name,
                    "error": str(e),
                }
            )
    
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
