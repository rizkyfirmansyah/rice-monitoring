"""GeoServer REST API client for publishing layers"""
import os
import re
import requests
from requests.auth import HTTPBasicAuth
from pathlib import Path
from typing import Optional, Dict, Any
import xml.etree.ElementTree as ET
import time
from app.config import settings
import logging
from sqlalchemy.engine.url import make_url

logger = logging.getLogger(__name__)


class GeoServerClient:
    """Client for interacting with GeoServer REST API"""

    @staticmethod
    def _default_internal_base_url() -> str:
        """Build container→GeoServer REST base from env parts when URLs are unset."""
        explicit = (
            getattr(settings, "GEOSERVER_INTERNAL_URL", None)
            or os.environ.get("GEOSERVER_INTERNAL_URL")
            or getattr(settings, "GEOSERVER_URL", None)
            or os.environ.get("GEOSERVER_URL")
            or ""
        ).strip().rstrip("/")
        if explicit:
            return explicit
        host = (
            getattr(settings, "GEOSERVER_HOST", None)
            or os.environ.get("GEOSERVER_HOST")
            or "geoserver"
        )
        port = (
            getattr(settings, "GEOSERVER_PORT", None)
            or os.environ.get("GEOSERVER_PORT")
            or "8080"
        )
        context = (
            getattr(settings, "GEOSERVER_CONTEXT_PATH", None)
            or os.environ.get("GEOSERVER_CONTEXT_PATH")
            or "/geoserver"
        )
        if not str(context).startswith("/"):
            context = f"/{context}"
        return f"http://{host}:{port}{context}".rstrip("/")
    
    def __init__(
        self,
        base_url: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        workspace: Optional[str] = None
    ):
        # Use internal URL for server-to-server REST calls (works inside Docker).
        # Fall back to legacy GEOSERVER_URL / host+port construction.
        self.base_url = (base_url or self._default_internal_base_url()).rstrip("/")
        self.username = username or settings.GEOSERVER_USERNAME or "admin"
        self.password = password or settings.GEOSERVER_PASSWORD or "geoserver"
        self.workspace = workspace or settings.GEOSERVER_WORKSPACE or "rice_monitoring"
        self.auth = HTTPBasicAuth(self.username, self.password)

    @staticmethod
    def _status_code_from_error(exc: Exception) -> Optional[int]:
        response = getattr(exc, "response", None)
        if response is None:
            return None
        return getattr(response, "status_code", None)

    def _wait_until_available(
        self,
        method: str,
        endpoint: str,
        *,
        attempts: int = 8,
        sleep_seconds: float = 0.5,
    ) -> bool:
        """Poll a GeoServer REST endpoint until it becomes available."""
        for attempt in range(1, attempts + 1):
            try:
                self._request(method, endpoint)
                return True
            except requests.exceptions.HTTPError as exc:
                # Keep retrying only for transient not-found states.
                if self._status_code_from_error(exc) != 404:
                    return False
            except Exception:
                # Network/transient errors may recover shortly.
                pass
            if attempt < attempts:
                time.sleep(sleep_seconds * attempt)
        return False

    def _extract_featuretype_names(self, payload: Dict[str, Any]) -> list[str]:
        """Extract feature type names from GeoServer featureTypes JSON payload."""
        out: list[str] = []
        feature_types = (payload or {}).get("featureTypes") or {}
        rows = feature_types.get("featureType") or []
        if isinstance(rows, dict):
            rows = [rows]
        for row in rows:
            if isinstance(row, str):
                name = row.strip()
            elif isinstance(row, dict):
                name = str(row.get("name") or "").strip()
            else:
                name = ""
            if name:
                out.append(name)
        return out

    def list_featuretypes(
        self,
        store_name: str,
        *,
        mode: str = "configured",
        workspace_name: Optional[str] = None,
    ) -> list[str]:
        """
        List feature type names in a datastore.
        mode:
          - configured (default)
          - available
          - available_with_geom
        """
        workspace_name = workspace_name or self.workspace
        params = {"list": mode} if mode else None
        try:
            resp = self._request(
                "GET",
                f"workspaces/{workspace_name}/datastores/{store_name}/featuretypes.json",
                params=params,
            )
            return self._extract_featuretype_names(resp.json() or {})
        except Exception:
            return []

    def style_exists(self, style_name: str, workspace_name: Optional[str] = None) -> bool:
        """Check style existence in workspace scope first, then global scope."""
        workspace_name = workspace_name or self.workspace
        try:
            self._request("GET", f"workspaces/{workspace_name}/styles/{style_name}.json")
            return True
        except requests.exceptions.HTTPError:
            pass
        except Exception:
            pass

        try:
            self._request("GET", f"styles/{style_name}.json")
            return True
        except requests.exceptions.HTTPError:
            return False
        except Exception:
            return False
        
    def _request(self, method: str, endpoint: str, **kwargs) -> requests.Response:
        """Make a request to GeoServer REST API"""
        url = f"{self.base_url}/rest/{endpoint}"
        kwargs.setdefault("auth", self.auth)
        kwargs.setdefault("timeout", 30)
        # Don't force Content-Type on GET/DELETE; GeoServer REST is picky and some endpoints
        # behave differently depending on representation (xml/json). Callers can override.
        headers = kwargs.pop("headers", None) or {}
        if method.upper() in ("POST", "PUT", "PATCH"):
            headers.setdefault("Content-Type", "application/xml")
        headers.setdefault("Accept", "application/json")
        kwargs["headers"] = headers
        
        try:
            response = requests.request(method, url, **kwargs)
            response.raise_for_status()
            return response
        except requests.exceptions.RequestException as e:
            logger.error(f"GeoServer API error: {e}")
            raise
    
    def workspace_exists(self, workspace_name: Optional[str] = None) -> bool:
        """Check if workspace exists"""
        workspace_name = workspace_name or self.workspace
        try:
            response = self._request("GET", f"workspaces/{workspace_name}.json")
            return response.status_code == 200
        except requests.exceptions.HTTPError:
            return False
    
    def create_workspace(self, workspace_name: Optional[str] = None) -> bool:
        """Create a workspace if it doesn't exist"""
        workspace_name = workspace_name or self.workspace
        if self.workspace_exists(workspace_name):
            logger.info(f"Workspace '{workspace_name}' already exists")
            return True
        
        try:
            xml = f'<workspace><name>{workspace_name}</name></workspace>'
            self._request("POST", "workspaces", data=xml)
            logger.info(f"Created workspace '{workspace_name}'")
            return True
        except Exception as e:
            logger.error(f"Failed to create workspace: {e}")
            return False
    
    def delete_datastore(self, store_name: str, store_type: str = "file") -> bool:
        """Delete a vector/coverage datastore and attached resources."""
        workspace_name = self.workspace
        endpoint = (
            f"workspaces/{workspace_name}/coveragestores/{store_name}"
            if store_type == "coverage"
            else f"workspaces/{workspace_name}/datastores/{store_name}"
        )
        try:
            self._request("DELETE", endpoint, params={"recurse": "true"})
            logger.info("Deleted %s store '%s'", store_type, store_name)
            return True
        except requests.exceptions.HTTPError as exc:
            if self._status_code_from_error(exc) == 404:
                return True
            logger.warning("Failed to delete %s store '%s': %s", store_type, store_name, exc)
            return False
        except Exception as exc:
            logger.warning("Failed to delete %s store '%s': %s", store_type, store_name, exc)
            return False

    def create_datastore(
        self,
        store_name: str,
        store_type: str = "file",
        path: Optional[str] = None,
        replace_existing: bool = False,
    ) -> bool:
        """Create a data store"""
        workspace_name = self.workspace
        exists = False

        # Coverage stores and vector datastores use different REST endpoints.
        if store_type == "coverage":
            try:
                self._request("GET", f"workspaces/{workspace_name}/coveragestores/{store_name}.json")
                exists = True
            except requests.exceptions.HTTPError:
                pass
        else:
            try:
                self._request("GET", f"workspaces/{workspace_name}/datastores/{store_name}.json")
                exists = True
            except requests.exceptions.HTTPError:
                pass

        if exists:
            if not replace_existing:
                if store_type == "coverage":
                    logger.info(f"Coverage store '{store_name}' already exists")
                else:
                    logger.info(f"Data store '{store_name}' already exists")
                return True
            if not self.delete_datastore(store_name, store_type=store_type):
                logger.error("Unable to replace existing %s store '%s'", store_type, store_name)
                return False
        
        try:
            if store_type == "file" and path:
                # File-based data store (for shapefiles)
                xml = f'''<dataStore>
                    <name>{store_name}</name>
                    <type>Shapefile</type>
                    <enabled>true</enabled>
                    <connectionParameters>
                        <entry key="url">file://{path}</entry>
                        <entry key="create spatial index">true</entry>
                    </connectionParameters>
                </dataStore>'''
            elif store_type == "coverage" and path:
                # Coverage store (for GeoTIFF) - path should be the target tif file.
                xml = f'''<coverageStore>
                    <name>{store_name}</name>
                    <workspace>
                        <name>{workspace_name}</name>
                    </workspace>
                    <type>GeoTIFF</type>
                    <enabled>true</enabled>
                    <url>file://{path}</url>
                </coverageStore>'''
            else:
                raise ValueError(f"Unsupported store type: {store_type}")

            endpoint = (
                f"workspaces/{workspace_name}/coveragestores"
                if store_type == "coverage"
                else f"workspaces/{workspace_name}/datastores"
            )
            self._request("POST", endpoint, data=xml)
            if store_type == "coverage":
                # Verify the coverage store is resolvable before returning success.
                if not self._wait_until_available(
                    "GET",
                    f"workspaces/{workspace_name}/coveragestores/{store_name}.json",
                ):
                    logger.error(f"Coverage store '{store_name}' not yet available after creation")
                    return False
                logger.info(f"Created coverage store '{store_name}'")
            else:
                if not self._wait_until_available(
                    "GET",
                    f"workspaces/{workspace_name}/datastores/{store_name}.json",
                ):
                    logger.error(f"Data store '{store_name}' not yet available after creation")
                    return False
                logger.info(f"Created data store '{store_name}'")
            return True
        except Exception as e:
            if store_type == "coverage":
                logger.error(f"Failed to create coverage store: {e}")
            else:
                logger.error(f"Failed to create data store: {e}")
            return False

    def delete_layer(self, layer_name: str) -> bool:
        """Delete a layer recursively (best-effort)."""
        workspace_name = self.workspace
        layer_ref = f"{workspace_name}:{layer_name}"
        try:
            self._request("DELETE", f"layers/{layer_ref}", params={"recurse": "true"})
            logger.info("Deleted layer '%s'", layer_ref)
            return True
        except requests.exceptions.HTTPError as exc:
            if self._status_code_from_error(exc) == 404:
                return True
            logger.warning("Failed to delete layer '%s': %s", layer_ref, exc)
            return False
        except Exception as exc:
            logger.warning("Failed to delete layer '%s': %s", layer_ref, exc)
            return False

    @staticmethod
    def _jndi_reference_name(resource_name: str) -> str:
        """Normalize Tomcat Resource name to GeoServer jndiReferenceName."""
        name = str(resource_name or "").strip().rstrip("}")
        if not name:
            name = "jdbc/rice_monitoring"
        if name.startswith("java:"):
            return name
        name = name.lstrip("/")
        return f"java:comp/env/{name}"

    @staticmethod
    def _postgres_jndi_enabled() -> bool:
        raw = os.environ.get("POSTGRES_JNDI_ENABLED", "true")
        return str(raw).strip().lower() not in ("0", "false", "no", "off")

    def create_postgis_jndi_datastore(
        self,
        store_name: str,
        *,
        jndi_resource_name: Optional[str] = None,
        schema: str = "public",
    ) -> bool:
        """Create a PostGIS (JNDI) datastore backed by Tomcat context.xml Resource."""
        workspace_name = self.workspace
        store_name = re.sub(r"[^0-9A-Za-z_]+", "_", str(store_name or "").strip()).strip("_")
        if not store_name:
            store_name = "inference_store"
        try:
            self._request("GET", f"workspaces/{workspace_name}/datastores/{store_name}.json")
            logger.info(f"Data store '{store_name}' already exists")
            return True
        except requests.exceptions.HTTPError:
            pass

        resource = (
            jndi_resource_name
            or os.environ.get("POSTGRES_JNDI_RESOURCE_NAME")
            or f"jdbc/{os.environ.get('POSTGRES_DB', 'rice_monitoring')}"
        )
        jndi_ref = self._jndi_reference_name(resource)

        try:
            xml = f"""<dataStore>
                <name>{store_name}</name>
                <type>PostGIS (JNDI)</type>
                <enabled>true</enabled>
                <connectionParameters>
                    <entry key="dbtype">postgis</entry>
                    <entry key="jndiReferenceName">{jndi_ref}</entry>
                    <entry key="schema">{schema}</entry>
                    <entry key="validate connections">true</entry>
                    <entry key="Expose primary keys">true</entry>
                </connectionParameters>
            </dataStore>"""
            self._request("POST", f"workspaces/{workspace_name}/datastores", data=xml)
            logger.info(
                f"Created PostGIS JNDI data store '{store_name}' (jndiReferenceName={jndi_ref})"
            )
            return True
        except Exception as e:
            logger.error(f"Failed to create PostGIS JNDI data store: {e}")
            return False

    def create_postgis_datastore(
        self,
        store_name: str,
        db_url: str,
        schema: str = "public",
        *,
        use_jndi: Optional[bool] = None,
    ) -> bool:
        """Create a PostGIS datastore (JNDI when POSTGRES_JNDI_ENABLED, else direct JDBC)."""
        if use_jndi if use_jndi is not None else self._postgres_jndi_enabled():
            return self.create_postgis_jndi_datastore(store_name, schema=schema)

        workspace_name = self.workspace
        try:
            self._request("GET", f"workspaces/{workspace_name}/datastores/{store_name}.json")
            logger.info(f"Data store '{store_name}' already exists")
            return True
        except requests.exceptions.HTTPError:
            pass

        try:
            url = make_url(db_url)
            host = url.host or "postgres"
            port = str(url.port or 5432)
            database = url.database or "postgres"
            user = url.username or "postgres"
            password = url.password or ""

            xml = f"""<dataStore>
                <name>{store_name}</name>
                <type>PostGIS</type>
                <enabled>true</enabled>
                <connectionParameters>
                    <entry key="dbtype">postgis</entry>
                    <entry key="host">{host}</entry>
                    <entry key="port">{port}</entry>
                    <entry key="database">{database}</entry>
                    <entry key="user">{user}</entry>
                    <entry key="passwd">{password}</entry>
                    <entry key="schema">{schema}</entry>
                    <entry key="validate connections">true</entry>
                    <entry key="Expose primary keys">true</entry>
                </connectionParameters>
            </dataStore>"""
            self._request("POST", f"workspaces/{workspace_name}/datastores", data=xml)
            logger.info(f"Created PostGIS data store '{store_name}'")
            return True
        except Exception as e:
            logger.error(f"Failed to create PostGIS data store: {e}")
            return False
    
    def publish_vector_layer(
        self,
        layer_name: str,
        store_name: str,
        style_name: Optional[str] = None,
        native_name: Optional[str] = None,
    ) -> bool:
        """Publish a vector layer from a data store"""
        workspace_name = self.workspace

        try:
            if not self._wait_until_available(
                "GET",
                f"workspaces/{workspace_name}/datastores/{store_name}.json",
            ):
                logger.error(f"Datastore '{store_name}' is not ready for publish")
                return False

            try:
                self._request("GET", f"layers/{workspace_name}:{layer_name}.json")
                logger.info(f"Layer '{layer_name}' already exists")
                if style_name:
                    self.set_layer_style(layer_name, style_name)
                return True
            except requests.exceptions.HTTPError as exc:
                # A broken catalog entry can raise 5xx on layer lookup. Clear it and retry publish.
                status = self._status_code_from_error(exc)
                if status and status != 404:
                    logger.warning(
                        "Layer lookup for '%s' returned status=%s; attempting cleanup",
                        layer_name,
                        status,
                    )
                    self.delete_layer(layer_name)

            # Prefer explicit nativeName if provided, else try the layer name first.
            native_candidates: list[str] = []
            first_native = (native_name or layer_name).strip()
            if first_native:
                native_candidates.append(first_native)

            # If default nativeName fails, fall back to datastore-advertised names.
            # This handles cases where GeoServer maps a slightly different native name.
            for mode in ("available_with_geom", "available"):
                for one in self.list_featuretypes(store_name, mode=mode, workspace_name=workspace_name):
                    if one not in native_candidates:
                        native_candidates.append(one)

            published = False
            last_error: Optional[Exception] = None
            for native_try in native_candidates or [layer_name]:
                xml = f"""<featureType>
                    <name>{layer_name}</name>
                    <nativeName>{native_try}</nativeName>
                    <enabled>true</enabled>
                    <title>{layer_name}</title>
                </featureType>"""
                for attempt in range(1, 4):
                    try:
                        self._request(
                            "POST",
                            f"workspaces/{workspace_name}/datastores/{store_name}/featuretypes?configure=all",
                            data=xml,
                        )
                        published = True
                        break
                    except Exception as exc:
                        last_error = exc
                        if attempt < 3:
                            time.sleep(0.8 * attempt)
                if published:
                    break

            if not published:
                if last_error is not None:
                    raise last_error
                logger.error(
                    "Unable to publish feature type '%s' from datastore '%s' (no native candidates worked)",
                    layer_name,
                    store_name,
                )
                return False

            # Verify the layer endpoint resolves before style assignment.
            if not self._wait_until_available("GET", f"layers/{workspace_name}:{layer_name}.json", attempts=8):
                logger.error("Layer '%s' not resolvable after publish", layer_name)
                return False

            if style_name:
                self.set_layer_style(layer_name, style_name)

            logger.info(f"Published vector layer '{layer_name}'")
            return True
        except Exception as e:
            logger.error(f"Failed to publish vector layer: {e}")
            return False
    
    def publish_raster_layer(self, layer_name: str, store_name: str,
                           style_name: Optional[str] = None) -> bool:
        """Publish a raster layer from a coverage store"""
        workspace_name = self.workspace
        
        try:
            # Check if layer already exists
            try:
                self._request(
                    "GET",
                    f"workspaces/{workspace_name}/coveragestores/{store_name}/coverages/{layer_name}.json",
                )
                logger.info(f"Layer '{layer_name}' already exists")
                if style_name:
                    self.set_layer_style(layer_name, style_name)
                return True
            except requests.exceptions.HTTPError:
                pass
            
            # Create coverage (raster layer)
            xml = f'''<coverage>
                <name>{layer_name}</name>
                <enabled>true</enabled>
                <title>{layer_name}</title>
            </coverage>'''
            
            self._request("POST", f"workspaces/{workspace_name}/coveragestores/{store_name}/coverages", data=xml)
            
            # Apply style if provided
            if style_name:
                self.set_layer_style(layer_name, style_name)
            
            logger.info(f"Published raster layer '{layer_name}'")
            return True
        except Exception as e:
            logger.error(f"Failed to publish raster layer: {e}")
            return False
    
    def set_layer_style(self, layer_name: str, style_name: str) -> bool:
        """Set style for a layer"""
        workspace_name = self.workspace
        
        try:
            style_payloads = [
                # Workspace-local style by name.
                f"<layer><defaultStyle><name>{style_name}</name><workspace>{workspace_name}</workspace></defaultStyle></layer>",
                # Workspace-qualified style name (fallback).
                f"<layer><defaultStyle><name>{workspace_name}:{style_name}</name></defaultStyle></layer>",
                # Global/simple style reference fallback.
                f"<layer><defaultStyle><name>{style_name}</name></defaultStyle></layer>",
            ]
            for xml in style_payloads:
                for attempt in range(1, 4):
                    try:
                        self._request("PUT", f"layers/{workspace_name}:{layer_name}", data=xml)
                        logger.info(f"Set style '{style_name}' for layer '{layer_name}'")
                        return True
                    except Exception:
                        if attempt >= 3:
                            break
                        time.sleep(0.5 * attempt)
            return False
        except Exception as e:
            logger.error(f"Failed to set layer style: {e}")
            return False
    
    def create_style(self, style_name: str, sld_content: str) -> bool:
        """Create a style (SLD) in GeoServer"""
        workspace_name = self.workspace
        
        
        try:
            # Check if style exists in workspace (then global) first.
            if self.style_exists(style_name, workspace_name=workspace_name):
                logger.info(f"Style '{style_name}' already exists")
                return True
            
            # Create style in workspace. GeoServer expects ?name=... when uploading raw SLD content.
            try:
                self._request(
                    "POST",
                    f"workspaces/{workspace_name}/styles",
                    params={"name": style_name},
                    data=sld_content,
                    headers={"Content-Type": "application/vnd.ogc.sld+xml", "Accept": "application/json"},
                )
            except requests.exceptions.HTTPError as exc:
                # GeoServer may return 403 even when style already exists in workspace scope.
                status = self._status_code_from_error(exc)
                body = ""
                try:
                    body = str(getattr(exc.response, "text", "") or "")
                except Exception:
                    body = ""
                if status == 403 and "already exists" in body.lower():
                    logger.info(f"Style '{style_name}' already exists (403)")
                    return True
                raise

            if not self._wait_until_available(
                "GET",
                f"workspaces/{workspace_name}/styles/{style_name}.json",
                attempts=6,
                sleep_seconds=0.4,
            ):
                logger.error("Style '%s' not resolvable after creation", style_name)
                return False
            logger.info(f"Created style '{style_name}'")
            return True
        except Exception as e:
            logger.error(f"Failed to create style: {e}")
            return False

    def _extract_bbox(self, payload: Dict[str, Any]) -> Optional[list[float]]:
        """Extract [minx, miny, maxx, maxy] from a GeoServer resource JSON payload."""
        if not isinstance(payload, dict):
            return None
        # coverage / featureType wrappers
        for wrapper in ("coverage", "featureType", "resource"):
            if wrapper in payload and isinstance(payload[wrapper], dict):
                payload = payload[wrapper]
                break

        box = payload.get("latLonBoundingBox") or payload.get("nativeBoundingBox")
        if isinstance(box, dict):
            try:
                minx = float(box.get("minx"))
                miny = float(box.get("miny"))
                maxx = float(box.get("maxx"))
                maxy = float(box.get("maxy"))
                return [minx, miny, maxx, maxy]
            except (TypeError, ValueError):
                return None
        return None

    def list_layers(self, workspace_name: Optional[str] = None) -> list[Dict[str, Any]]:
        """
        List published layers in a workspace (default: rice_monitoring).

        Returns list of dicts:
          name, title, qualified_name, enabled, store, type, bbox
        """
        workspace_name = workspace_name or self.workspace or "rice_monitoring"
        try:
            resp = self._request("GET", f"workspaces/{workspace_name}/layers.json")
            payload = resp.json() or {}
        except Exception as exc:
            logger.error("Failed to list layers for workspace '%s': %s", workspace_name, exc)
            return []

        layers_block = (payload.get("layers") or {})
        rows = layers_block.get("layer") or []
        if isinstance(rows, dict):
            rows = [rows]
        if not isinstance(rows, list):
            return []

        out: list[Dict[str, Any]] = []
        for row in rows:
            if isinstance(row, str):
                name = row.strip()
            elif isinstance(row, dict):
                name = str(row.get("name") or "").strip()
            else:
                name = ""
            if not name:
                continue

            qualified = f"{workspace_name}:{name}"
            title = name
            enabled = True
            store = None
            layer_type = None
            bbox = None

            try:
                detail = self._request("GET", f"layers/{qualified}.json").json() or {}
                layer_obj = detail.get("layer") if isinstance(detail, dict) else None
                if isinstance(layer_obj, dict):
                    enabled = str(layer_obj.get("enabled", "true")).lower() not in ("false", "0", "no")
                    layer_type = layer_obj.get("type")
                    default_style = layer_obj.get("defaultStyle") or {}
                    if isinstance(default_style, dict) and default_style.get("name"):
                        pass
                    resource = layer_obj.get("resource") or {}
                    href = ""
                    if isinstance(resource, dict):
                        href = str(resource.get("href") or "")
                        title = str(resource.get("name") or title)
                    # Prefer resource detail for title + bbox
                    if href:
                        try:
                            # href is absolute GeoServer REST URL; use requests with auth
                            res = requests.get(href, auth=self.auth, timeout=20, headers={"Accept": "application/json"})
                            res.raise_for_status()
                            res_json = res.json() or {}
                            bbox = self._extract_bbox(res_json)
                            for wrapper in ("coverage", "featureType"):
                                node = res_json.get(wrapper) if isinstance(res_json, dict) else None
                                if isinstance(node, dict):
                                    title = str(node.get("title") or node.get("name") or title)
                                    store_obj = node.get("store") or {}
                                    if isinstance(store_obj, dict):
                                        store = store_obj.get("name")
                                    break
                        except Exception:
                            pass
            except Exception as exc:
                logger.debug("Could not fetch layer detail for %s: %s", qualified, exc)

            out.append(
                {
                    "name": name,
                    "title": title or name,
                    "qualified_name": qualified,
                    "enabled": enabled,
                    "store": store,
                    "type": layer_type,
                    "bbox": bbox,
                }
            )

        out.sort(key=lambda item: str(item.get("title") or item.get("name") or "").lower())
        return out

    def public_wms_url(self, workspace_name: Optional[str] = None) -> str:
        """Browser-facing WMS endpoint for a workspace."""
        workspace_name = workspace_name or self.workspace or "rice_monitoring"
        public_base = (
            getattr(settings, "GEOSERVER_PUBLIC_URL", None)
            or os.environ.get("GEOSERVER_PUBLIC_URL")
            or ""
        ).rstrip("/")
        if public_base:
            return f"{public_base}/{workspace_name}/wms"
        # Same-origin relative path works behind nginx / Vite proxy
        return f"/geoserver/{workspace_name}/wms"
