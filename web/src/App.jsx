import React, { useEffect } from "react";
import { Routes, Route, Outlet, Navigate } from "react-router-dom";
import LoginPage from "./pages/LoginPage";
import RoleManagementPage from "./pages/RoleManagementPage";
import Navbar from "./components/Navbar";
import ConfigManager from "./components/ConfigManager";
import { RoleProvider, useRole } from "./context/RoleContext";
import { isLoggedIn } from "./utils/auth";

const ProtectedLayout = () => {
  const { syncFromAuth } = useRole();

  useEffect(() => {
    syncFromAuth();
  }, [syncFromAuth]);

  return (
    <>
      <Navbar />
      <Outlet />
    </>
  );
};

const ProtectedRoute = ({ children }) => {
  if (!isLoggedIn()) {
    return <Navigate to="/" replace />;
  }
  return children;
};

/** System Admin only — analysts are sent back to the ops dashboard. */
const AdminOnlyRoute = ({ children }) => {
  const { isAdmin, syncFromAuth } = useRole();

  useEffect(() => {
    syncFromAuth();
  }, [syncFromAuth]);

  if (!isAdmin) {
    return <Navigate to="/config" replace />;
  }
  return children;
};

const App = () => {
  return (
    <RoleProvider>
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
          <Route
            path="roles"
            element={
              <AdminOnlyRoute>
                <RoleManagementPage />
              </AdminOnlyRoute>
            }
          />
          {/* Convenience alias for System Admin entry */}
          <Route path="admin" element={<Navigate to="/roles" replace />} />
        </Route>

        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </RoleProvider>
  );
};

export default App;
