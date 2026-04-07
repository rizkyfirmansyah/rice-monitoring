import React from "react";
import { Link, useNavigate } from "react-router-dom";
import { logout } from "../utils/auth";
import "./Navbar.css";

const Navbar = () => {
  const navigate = useNavigate();
  const geoserverWebUrl = `${window.location.origin}/geoserver/web/`;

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
          <a href="/docs" target="_blank" rel="noopener noreferrer">
            API Docs (Swagger)
          </a>
        </li>
        <li>
          <a href="/redoc" target="_blank" rel="noopener noreferrer">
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
