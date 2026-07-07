import React from 'react';

export default function NavSidebar({
  categorized,
  activeGroup,
  showMobileNav,
  setShowMobileNav,
  scrollToGroup,
  getGroupId,
}) {
  return (
    <nav className="config-nav">
      <div className="nav-header">
        <h3>Quick Navigation</h3>
        <button className="nav-toggle" onClick={() => setShowMobileNav(!showMobileNav)} aria-label="Toggle navigation">
          <span className={showMobileNav ? 'open' : ''}>☰</span>
        </button>
      </div>
      <ul className={`nav-list ${showMobileNav ? 'mobile-open' : ''}`}>
        <li key="Master Pipeline">
          <button
            className={`nav-item ${activeGroup === 'Master Pipeline' ? 'active' : ''}`}
            onClick={() => scrollToGroup('Master Pipeline')}
          >
            <span className="nav-item-name">Scheduled Pipeline</span>
            <span className="nav-item-count">Auto</span>
          </button>
        </li>
        <li key="Training Samples">
          <button
            className={`nav-item ${activeGroup === 'Training Samples' ? 'active' : ''}`}
            onClick={() => scrollToGroup('Training Samples')}
          >
            <span className="nav-item-name">Training Samples</span>
            <span className="nav-item-count">Map</span>
          </button>
        </li>
        <li key="Role Management">
          <button
            className={`nav-item ${activeGroup === 'Role Management' ? 'active' : ''}`}
            onClick={() => scrollToGroup('Role Management')}
          >
            <span className="nav-item-name">Role Management</span>
            <span className="nav-item-count">Auth</span>
          </button>
        </li>
        {Object.keys(categorized).map((category) => {
          const keys = categorized[category];
          if (keys.length === 0) return null;
          const count = keys.length;
          return (
            <li key={category}>
              <button
                className={`nav-item ${activeGroup === category ? 'active' : ''}`}
                onClick={() => scrollToGroup(category)}
              >
                <span className="nav-item-name">{category}</span>
                <span className="nav-item-count">{count}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}


