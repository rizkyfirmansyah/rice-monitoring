import React from "react";
import { Routes, Route, Outlet, Navigate } from "react-router-dom";
import LoginPage from "./pages/LoginPage";
import RoleManagementPage from "./pages/RoleManagementPage";
import Navbar from "./components/Navbar";
import ConfigManager from "./components/ConfigManager";
import { isLoggedIn } from "./utils/auth";

const ProtectedLayout = () => (
  <>
    <Navbar />
    <Outlet />
  </>
);

const ProtectedRoute = ({ children }) => {
  if (!isLoggedIn()) {
    return <Navigate to="/" replace />;
  }
  return children;
};

const App = () => {
  return (
    <Routes>
      <Route path="/" element={<LoginPage />} />

      <Route
        element={
          <ProtectedRoute>
            <ProtectedLayout />
          </ProtectedRoute>
        }
      >
        <Route path="config" element={<ConfigManager />} />
        <Route path="roles" element={<RoleManagementPage />} />
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
};

export default App;
