import React, { useState, useEffect } from 'react';
import { Toast, ToastContainer, Modal, Button, Form } from 'react-bootstrap';

const RoleManagementPanel = () => {
  const [adminUsername, setAdminUsername] = useState('admin');
  const [showEditModal, setShowEditModal] = useState(false);
  const [showPasswordModal, setShowPasswordModal] = useState(false);
  const [showToast, setShowToast] = useState(false);
  const [toastMessage, setToastMessage] = useState('');
  
  const [editForm, setEditForm] = useState({ username: '' });
  const [passwordForm, setPasswordForm] = useState({ password: '' });

  useEffect(() => {
    const fromStorage = localStorage.getItem('rice_monitoring_auth_creds');
    if (fromStorage) {
      try {
        const creds = JSON.parse(fromStorage);
        if (creds.username) setAdminUsername(creds.username);
      } catch (e) {
        console.error('Failed to parse credentials', e);
      }
    }
  }, []);

  const triggerToast = (msg) => {
    setToastMessage(msg);
    setShowToast(true);
  };

  const handleEditSubmit = () => {
    if (editForm.username.trim() === '') {
      alert('Username cannot be empty');
      return;
    }
    
    setAdminUsername(editForm.username);
    
    // Save to localStorage as our mock backend
    const currentCreds = JSON.parse(localStorage.getItem('rice_monitoring_auth_creds') || '{"password": "admin"}');
    localStorage.setItem('rice_monitoring_auth_creds', JSON.stringify({
      ...currentCreds,
      username: editForm.username,
    }));

    setShowEditModal(false);
    triggerToast('Role access updated successfully.');
  };

  const handlePasswordSubmit = () => {
    if (passwordForm.password.trim() === '') {
      alert('Password cannot be empty');
      return;
    }
    
    const currentCreds = JSON.parse(localStorage.getItem('rice_monitoring_auth_creds') || `{"username": "${adminUsername}"}`);
    localStorage.setItem('rice_monitoring_auth_creds', JSON.stringify({
      ...currentCreds,
      password: passwordForm.password,
    }));

    setShowPasswordModal(false);
    setPasswordForm({ password: '' });
    triggerToast('Password changed successfully.');
  };

  const handleDelete = () => {
    if (window.confirm('Are you sure you want to delete this role? (Note: It will recreate default admin for demo purposes)')) {
      localStorage.removeItem('rice_monitoring_auth_creds');
      setAdminUsername('admin');
      triggerToast('Role deleted successfully.');
    }
  };

  return (
    <div id="group-role-management" className="tw-panel mt-4 p-6 bg-white rounded-lg shadow-sm mb-4">
      <ToastContainer position="top-end" className="p-3" style={{ position: 'fixed', zIndex: 9999 }}>
        <Toast 
          bg="success" 
          show={showToast} 
          onClose={() => setShowToast(false)} 
          delay={3000} 
          autohide
        >
          <Toast.Header>
            <strong className="me-auto text-dark">Success</strong>
          </Toast.Header>
          <Toast.Body className="text-white">{toastMessage}</Toast.Body>
        </Toast>
      </ToastContainer>

      <h3 className="text-2xl font-bold text-gray-800 mb-6">Role Management</h3>
      
      <div className="overflow-x-auto">
        <table className="min-w-full divide-y divide-gray-200">
          <thead className="bg-gray-50">
            <tr>
              <th scope="col" className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Role Name</th>
              <th scope="col" className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Username</th>
              <th scope="col" className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Actions</th>
            </tr>
          </thead>
          <tbody className="bg-white divide-y divide-gray-200">
            <tr>
              <td className="px-6 py-4 whitespace-nowrap text-sm font-medium text-gray-900">Administrator</td>
              <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">{adminUsername}</td>
              <td className="px-6 py-4 whitespace-nowrap text-sm font-medium space-x-3">
                <button 
                  onClick={() => {
                    setEditForm({ username: adminUsername });
                    setShowEditModal(true);
                  }}
                  className="text-indigo-600 hover:text-indigo-900"
                >
                  Edit
                </button>
                <button 
                  onClick={() => setShowPasswordModal(true)}
                  className="text-green-600 hover:text-green-900"
                >
                  Change Password
                </button>
                <button 
                  onClick={handleDelete}
                  className="text-red-600 hover:text-red-900"
                >
                  Delete
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      {/* Edit Modal */}
      <Modal show={showEditModal} onHide={() => setShowEditModal(false)} centered>
        <Modal.Header closeButton>
          <Modal.Title>Edit Role Access</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <Form.Group className="mb-3">
            <Form.Label>Username</Form.Label>
            <Form.Control 
              type="text" 
              value={editForm.username}
              onChange={(e) => setEditForm({ ...editForm, username: e.target.value })}
            />
          </Form.Group>
        </Modal.Body>
        <Modal.Footer>
          <Button variant="secondary" onClick={() => setShowEditModal(false)}>Cancel</Button>
          <Button variant="primary" onClick={handleEditSubmit}>Save Changes</Button>
        </Modal.Footer>
      </Modal>

      {/* Change Password Modal */}
      <Modal show={showPasswordModal} onHide={() => setShowPasswordModal(false)} centered>
        <Modal.Header closeButton>
          <Modal.Title>Change Password</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <Form.Group className="mb-3">
            <Form.Label>New Password</Form.Label>
            <Form.Control 
              type="password" 
              value={passwordForm.password}
              onChange={(e) => setPasswordForm({ ...passwordForm, password: e.target.value })}
            />
          </Form.Group>
        </Modal.Body>
        <Modal.Footer>
          <Button variant="secondary" onClick={() => setShowPasswordModal(false)}>Cancel</Button>
          <Button variant="success" onClick={handlePasswordSubmit}>Update Password</Button>
        </Modal.Footer>
      </Modal>
    </div>
  );
};

export default RoleManagementPanel;
