import React from 'react';

export default function VariablesPanel({
  categorized,
  getGroupId,
  editing,
  schema,
  getVariableInfo,
  handleChange,
  handleDelete,
}) {
  return (
    <>
      {Object.keys(categorized).map((category) => {
        const keys = categorized[category];
        if (keys.length === 0) return null;

        return (
          <div key={category} id={getGroupId(category)} className="config-group">
            <h3 className="group-title">
              {category}
              <span className="group-count">({keys.length})</span>
            </h3>
            <div className="variables-list">
              {keys.map((key) => {
                const info = getVariableInfo(key);
                const label = info.display_name || key;
                const value = editing[key] || '';
                const isSensitive = info.sensitive;

                return (
                  <div key={key} className="variable-item">
                    <div className="variable-header">
                      <label className="variable-label">
                        {label}
                        {info.required && <span className="required">*</span>}
                      </label>
                      <button onClick={() => handleDelete(key)} className="btn-delete" title="Delete variable">
                        ×
                      </button>
                    </div>
                    {info.description && <div className="variable-description">{info.description}</div>}
                    <div className="variable-input-group">
                      <input
                        type={isSensitive ? 'password' : 'text'}
                        className="variable-input"
                        value={value}
                        onChange={(e) => handleChange(key, e.target.value)}
                        placeholder={info.default || `Enter ${String(label).toLowerCase().replace(/_/g, ' ')}`}
                      />
                      <span className="variable-type">{info.type}</span>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        );
      })}
    </>
  );
}


