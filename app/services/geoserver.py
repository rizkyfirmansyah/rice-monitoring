"""GeoServer REST API client for publishing layers"""
import requests
from requests.auth import HTTPBasicAuth
from pathlib import Path
from typing import Optional, Dict, Any
import xml.etree.ElementTree as ET
from app.config import settings
import logging
from sqlalchemy.engine.url import make_url

logger = logging.getLogger(__name__)


class GeoServerClient:
    """Client for interacting with GeoServer REST API"""
    
    def __init__(
        self,
        base_url: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        workspace: Optional[str] = None
    ):
        # Use internal URL for server-to-server REST calls (works inside Docker).
        # Fall back to legacy GEOSERVER_URL for backward compatibility.
        self.base_url = (
            base_url
            or settings.GEOSERVER_INTERNAL_URL
            or settings.GEOSERVER_URL
            or "http://geoserver:8080/geoserver"
        )
        self.username = username or settings.GEOSERVER_USERNAME or "admin"
        self.password = password or settings.GEOSERVER_PASSWORD or "geoserver"
        self.workspace = workspace or settings.GEOSERVER_WORKSPACE or "rice_monitoring"
        self.auth = HTTPBasicAuth(self.username, self.password)
        
    def _request(self, method: str, endpoint: str, **kwargs) -> requests.Response:
        """Make a request to GeoServer REST API"""
        url = f"{self.base_url}/rest/{endpoint}"
        kwargs.setdefault("auth", self.auth)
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
    
    def create_datastore(self, store_name: str, store_type: str = "file", 
                        path: Optional[str] = None) -> bool:
        """Create a data store"""
        workspace_name = self.workspace
        
        # Coverage stores and vector datastores use different REST endpoints.
        if store_type == "coverage":
            try:
                self._request("GET", f"workspaces/{workspace_name}/coveragestores/{store_name}.json")
                logger.info(f"Coverage store '{store_name}' already exists")
                return True
            except requests.exceptions.HTTPError:
                pass
        else:
            try:
                self._request("GET", f"workspaces/{workspace_name}/datastores/{store_name}.json")
                logger.info(f"Data store '{store_name}' already exists")
                return True
            except requests.exceptions.HTTPError:
                pass
        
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
                self._request("GET", f"workspaces/{workspace_name}/coveragestores/{store_name}.json")
                logger.info(f"Created coverage store '{store_name}'")
            else:
                logger.info(f"Created data store '{store_name}'")
            return True
        except Exception as e:
            if store_type == "coverage":
                logger.error(f"Failed to create coverage store: {e}")
            else:
                logger.error(f"Failed to create data store: {e}")
            return False

    def create_postgis_datastore(
        self,
        store_name: str,
        db_url: str,
        schema: str = "public",
    ) -> bool:
        """Create a PostGIS datastore from a SQLAlchemy-style DATABASE_URL."""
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
            # Check if layer already exists
            try:
                self._request(
                    "GET",
                    f"workspaces/{workspace_name}/datastores/{store_name}/featuretypes/{layer_name}.json",
                )
                logger.info(f"Layer '{layer_name}' already exists")
                if style_name:
                    self.set_layer_style(layer_name, style_name)
                return True
            except requests.exceptions.HTTPError:
                pass
            
            # Create feature type (layer)
            native_name_xml = (
                f"<nativeName>{native_name}</nativeName>" if native_name else ""
            )
            xml = f"""<featureType>
                <name>{layer_name}</name>
                {native_name_xml}
                <enabled>true</enabled>
                <title>{layer_name}</title>
            </featureType>"""
            
            self._request("POST", f"workspaces/{workspace_name}/datastores/{store_name}/featuretypes", data=xml)
            
            # Apply style if provided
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
            xml = f'<layer><defaultStyle><name>{style_name}</name></defaultStyle></layer>'
            self._request("PUT", f"layers/{workspace_name}:{layer_name}", data=xml)
            logger.info(f"Set style '{style_name}' for layer '{layer_name}'")
            return True
        except Exception as e:
            logger.error(f"Failed to set layer style: {e}")
            return False
    
    def create_style(self, style_name: str, sld_content: str) -> bool:
        """Create a style (SLD) in GeoServer"""
        workspace_name = self.workspace
        
        
        try:
            # Check if style exists
            try:
                # GeoServer REST expects an explicit representation.
                self._request("GET", f"styles/{style_name}.json")
                logger.info(f"Style '{style_name}' already exists")
                return True
            except requests.exceptions.HTTPError:
                pass
            
            # Create style in workspace. GeoServer expects ?name=... when uploading raw SLD content.
            self._request(
                "POST",
                f"workspaces/{workspace_name}/styles",
                params={"name": style_name},
                data=sld_content,
                headers={"Content-Type": "application/vnd.ogc.sld+xml", "Accept": "application/json"},
            )
            logger.info(f"Created style '{style_name}'")
            return True
        except Exception as e:
            logger.error(f"Failed to create style: {e}")
            return False
