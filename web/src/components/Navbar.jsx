import React from "react";
import { Link, useNavigate } from "react-router-dom";
import { logout } from "../utils/auth";
import { API_BASE_URL } from "./ConfigManager/utils";
import "./Navbar.css";

const Navbar = () => {
  const navigate = useNavigate();
  const geoserverWebUrl = `${window.location.origin}/geoserver/web/`;
  const apiBase = String(API_BASE_URL || window.location.origin).replace(/\/$/, "");
  const swaggerDocsUrl = `${apiBase}/docs`;
  const redocDocsUrl = `${apiBase}/redoc`;

  const handleLogout = () => {
    logout();
    navigate("/", { replace: true });
  };

  return (
    <nav className="navbar">
      <div className="navbar-brand">
        <Link to="/config">Rice Monitoring</Link>
      </div>
      <ul className="navbar-links">
        <li>
          <Link to="/config">Configuration</Link>
        </li>
        <li>
          <Link to="/config" onClick={() => {
            setTimeout(() => {
              const el = document.getElementById('group-role-management');
              if (el) {
                const headerOffset = 100;
                const elementPosition = el.getBoundingClientRect().top;
                const offsetPosition = elementPosition + window.pageYOffset - headerOffset;
                window.scrollTo({ top: offsetPosition, behavior: 'smooth' });
              }
            }, 100);
          }}>
            Role Management
          </Link>
        </li>
        <li>
          <a href={swaggerDocsUrl} target="_blank" rel="noopener noreferrer">
            API Docs (Swagger)
          </a>
        </li>
        <li>
          <a href={redocDocsUrl} target="_blank" rel="noopener noreferrer">
            API Docs (ReDoc)
          </a>
        </li>
        <li>
          <a
            href={geoserverWebUrl}
            target="_blank"
            rel="noopener noreferrer"
          >
            GeoServer
          </a>
        </li>
        <li>
          <button type="button" className="navbar-logout" onClick={handleLogout}>
            Logout
          </button>
        </li>
      </ul>
    </nav>
  );
};

export default Navbar;
