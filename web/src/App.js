import React from 'react';
import { Routes, Route, Navigate } from 'react-router-dom';
import './App.css';
import ConfigManager from './components/ConfigManager';

function App() {
  return (
    <div className="App">
      <header className="App-header">
        <h1>Rice Monitoring Configuration Manager</h1>
        <p>Manage environment variables for the Rice Monitoring system</p>
      </header>
      <main className="App-main">
        <Routes>
          <Route path="/config" element={<ConfigManager />} />
          <Route path="/" element={<Navigate to="/config" replace />} />
        </Routes>
      </main>
    </div>
  );
}

export default App;


