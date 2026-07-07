import React from 'react';
import RoleManagementPanel from '../components/ConfigManager/RoleManagementPanel';
import './RoleManagementPage.css';

const RoleManagementPage = () => {
  return (
    <div className="role-management-page">
      <div className="role-management-page-inner">
        <RoleManagementPanel />
      </div>
    </div>
  );
};

export default RoleManagementPage;
