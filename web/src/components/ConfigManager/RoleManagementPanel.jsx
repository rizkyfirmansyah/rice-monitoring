import React, { useState, useEffect } from 'react';
import { Toast, ToastContainer, Modal, Button, Form } from 'react-bootstrap';
import { loadAdministrators, saveAdministrators } from '../../utils/auth';

const EditIcon = () => (
  <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="currentColor" viewBox="0 0 16 16" aria-hidden="true">
    <path d="M12.146.146a.5.5 0 0 1 .708 0l3 3a.5.5 0 0 1 0 .708l-10 10a.5.5 0 0 1-.168.11l-5 2a.5.5 0 0 1-.65-.65l2-5a.5.5 0 0 1 .11-.168l10-10zM11.207 2.5 13.5 4.793 14.793 3.5 12.5 1.207 11.207 2.5zm1.586 3L10.5 3.207 4 9.707V10h.5a.5.5 0 0 1 .5.5v.5h.5a.5.5 0 0 1 .5.5v.5h.293l6.5-6.5zm-9.761 5.175-.106.106-1.528 3.821 3.821-1.528.106-.106A.5.5 0 0 1 5 12.5V12h-.5a.5.5 0 0 1-.5-.5V11h-.5a.5.5 0 0 1-.468-.325z" />
  </svg>
);

const KeyIcon = () => (
  <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="currentColor" viewBox="0 0 16 16" aria-hidden="true">
    <path d="M0 8a4 4 0 0 1 7.874-1h.176A3.97 3.97 0 0 1 12 4a4 4 0 0 1 4 4v1h-2a3 3 0 0 0-3-3H4.9A4 4 0 0 1 8 6.5V8H6.5a2.5 2.5 0 0 0 0 5H10v1a4 4 0 0 1-8 0V8z" />
    <path d="M8 11a1 1 0 1 0 0 2 1 1 0 0 0 0-2z" />
  </svg>
);

const TrashIcon = () => (
  <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="currentColor" viewBox="0 0 16 16" aria-hidden="true">
    <path d="M5.5 5.5A.5.5 0 0 1 6 6v6a.5.5 0 0 1-1 0V6a.5.5 0 0 1 .5-.5zm2.5 0a.5.5 0 0 1 .5.5v6a.5.5 0 0 1-1 0V6a.5.5 0 0 1 .5-.5zm3 .5a.5.5 0 0 0-1 0v6a.5.5 0 0 0 1 0V6z" />
    <path fillRule="evenodd" d="M14.5 3a1 1 0 0 1-1 1H13v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V4h-.5a1 1 0 0 1-1-1V2a1 1 0 0 1 1-1H6a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1h3.5a1 1 0 0 1 1 1v1zM4.118 4 4 4.059V13a1 1 0 0 0 1 1h6a1 1 0 0 0 1-1V4.059L11.882 4H4.118zM2.5 3V2h11v1h-11z" />
  </svg>
);

const PlusIcon = () => (
  <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="currentColor" viewBox="0 0 16 16" aria-hidden="true">
    <path fillRule="evenodd" d="M8 2a.5.5 0 0 1 .5.5v5h5a.5.5 0 0 1 0 1h-5v5a.5.5 0 0 1-1 0v-5h-5a.5.5 0 0 1 0-1h5v-5A.5.5 0 0 1 8 2z" />
  </svg>
);

const createAdminId = () => {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return `admin-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
};

const RoleManagementPanel = () => {
  const [admins, setAdmins] = useState([]);
  const [selectedAdminId, setSelectedAdminId] = useState(null);
  const [showAddModal, setShowAddModal] = useState(false);
  const [showEditModal, setShowEditModal] = useState(false);
  const [showPasswordModal, setShowPasswordModal] = useState(false);
  const [showDeleteModal, setShowDeleteModal] = useState(false);
  const [showToast, setShowToast] = useState(false);
  const [toastMessage, setToastMessage] = useState('');

  const [addForm, setAddForm] = useState({ username: '', password: '' });
  const [editForm, setEditForm] = useState({ username: '' });
  const [passwordForm, setPasswordForm] = useState({ password: '' });
  const [deleteConfirmUsername, setDeleteConfirmUsername] = useState('');

  const selectedAdmin = admins.find((admin) => admin.id === selectedAdminId) || null;

  useEffect(() => {
    setAdmins(loadAdministrators());
  }, []);

  const persistAdmins = (nextAdmins) => {
    setAdmins(nextAdmins);
    saveAdministrators(nextAdmins);
  };

  const triggerToast = (msg) => {
    setToastMessage(msg);
    setShowToast(true);
  };

  const closeAddModal = () => {
    setShowAddModal(false);
    setAddForm({ username: '', password: '' });
  };

  const closeDeleteModal = () => {
    setShowDeleteModal(false);
    setDeleteConfirmUsername('');
    setSelectedAdminId(null);
  };

  const handleAddSubmit = () => {
    const username = addForm.username.trim();
    const password = addForm.password.trim();

    if (!username || !password) {
      alert('Username and password are required');
      return;
    }

    if (admins.some((admin) => admin.username === username)) {
      alert('An administrator with this username already exists');
      return;
    }

    persistAdmins([
      ...admins,
      { id: createAdminId(), username, password },
    ]);

    closeAddModal();
    triggerToast('Administrator added successfully.');
  };

  const handleEditSubmit = () => {
    const username = editForm.username.trim();
    if (!username) {
      alert('Username cannot be empty');
      return;
    }

    if (admins.some((admin) => admin.id !== selectedAdminId && admin.username === username)) {
      alert('An administrator with this username already exists');
      return;
    }

    persistAdmins(
      admins.map((admin) => (
        admin.id === selectedAdminId ? { ...admin, username } : admin
      )),
    );

    setShowEditModal(false);
    setSelectedAdminId(null);
    triggerToast('Role access updated successfully.');
  };

  const handlePasswordSubmit = () => {
    const password = passwordForm.password.trim();
    if (!password) {
      alert('Password cannot be empty');
      return;
    }

    persistAdmins(
      admins.map((admin) => (
        admin.id === selectedAdminId ? { ...admin, password } : admin
      )),
    );

    setShowPasswordModal(false);
    setPasswordForm({ password: '' });
    setSelectedAdminId(null);
    triggerToast('Password changed successfully.');
  };

  const handleDeleteConfirm = () => {
    if (!selectedAdmin || deleteConfirmUsername !== selectedAdmin.username) {
      return;
    }

    if (admins.length <= 1) {
      alert('At least one administrator must remain.');
      closeDeleteModal();
      return;
    }

    persistAdmins(admins.filter((admin) => admin.id !== selectedAdminId));
    closeDeleteModal();
    triggerToast('Administrator deleted successfully.');
  };

  const canConfirmDelete = selectedAdmin && deleteConfirmUsername === selectedAdmin.username;

  return (
    <div className="tw-panel p-6 bg-white rounded-lg shadow-sm">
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

      <div className="d-flex justify-content-between align-items-start mb-6">
        <div>
          <h3 className="text-2xl font-bold text-gray-800 mb-2">Role Management</h3>
          <p className="text-sm text-gray-500 mb-0">Manage administrator access credentials for the application.</p>
        </div>
        <Button
          variant="primary"
          size="sm"
          title="Add administrator"
          aria-label="Add administrator"
          onClick={() => setShowAddModal(true)}
        >
          <PlusIcon />
        </Button>
      </div>

      <div className="overflow-x-auto">
        <table className="min-w-full divide-y divide-gray-200">
          <thead className="bg-gray-50">
            <tr>
              <th scope="col" className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Role Name</th>
              <th scope="col" className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Username</th>
              <th scope="col" className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">Actions</th>
            </tr>
          </thead>
          <tbody className="bg-white divide-y divide-gray-200">
            {admins.map((admin) => (
              <tr key={admin.id}>
                <td className="px-6 py-4 whitespace-nowrap text-sm font-medium text-gray-900">Administrator</td>
                <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">{admin.username}</td>
                <td className="px-6 py-4 whitespace-nowrap text-sm">
                  <div className="d-flex justify-content-end align-items-center gap-2">
                    <Button
                      variant="outline-primary"
                      size="sm"
                      title="Edit role access"
                      aria-label="Edit role access"
                      onClick={() => {
                        setSelectedAdminId(admin.id);
                        setEditForm({ username: admin.username });
                        setShowEditModal(true);
                      }}
                    >
                      <EditIcon />
                    </Button>
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      title="Change password"
                      aria-label="Change password"
                      onClick={() => {
                        setSelectedAdminId(admin.id);
                        setShowPasswordModal(true);
                      }}
                    >
                      <KeyIcon />
                    </Button>
                    <Button
                      variant="outline-danger"
                      size="sm"
                      title="Delete administrator"
                      aria-label="Delete administrator"
                      onClick={() => {
                        setSelectedAdminId(admin.id);
                        setShowDeleteModal(true);
                      }}
                    >
                      <TrashIcon />
                    </Button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <Modal show={showAddModal} onHide={closeAddModal} centered>
        <Modal.Header closeButton>
          <Modal.Title>Add Administrator</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <Form.Group className="mb-3">
            <Form.Label>Username</Form.Label>
            <Form.Control
              type="text"
              value={addForm.username}
              onChange={(e) => setAddForm({ ...addForm, username: e.target.value })}
              placeholder="Enter username"
              autoComplete="off"
            />
          </Form.Group>
          <Form.Group>
            <Form.Label>Password</Form.Label>
            <Form.Control
              type="password"
              value={addForm.password}
              onChange={(e) => setAddForm({ ...addForm, password: e.target.value })}
              placeholder="Enter password"
              autoComplete="new-password"
            />
          </Form.Group>
        </Modal.Body>
        <Modal.Footer>
          <Button variant="secondary" onClick={closeAddModal}>Cancel</Button>
          <Button variant="primary" onClick={handleAddSubmit}>Add Administrator</Button>
        </Modal.Footer>
      </Modal>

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

      <Modal show={showDeleteModal} onHide={closeDeleteModal} centered>
        <Modal.Header closeButton>
          <Modal.Title>Confirm Deletion</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <p className="mb-3">
            Are you sure you want to delete this administrator?
          </p>
          <p className="mb-3">
            Type <strong>{selectedAdmin?.username}</strong> below to confirm deletion.
          </p>
          <Form.Group>
            <Form.Label>Username</Form.Label>
            <Form.Control
              type="text"
              value={deleteConfirmUsername}
              onChange={(e) => setDeleteConfirmUsername(e.target.value)}
              placeholder="Enter username to confirm"
              autoComplete="off"
            />
          </Form.Group>
        </Modal.Body>
        <Modal.Footer>
          <Button variant="secondary" onClick={closeDeleteModal}>Cancel</Button>
          <Button variant="danger" onClick={handleDeleteConfirm} disabled={!canConfirmDelete}>
            Delete
          </Button>
        </Modal.Footer>
      </Modal>
    </div>
  );
};

export default RoleManagementPanel;
