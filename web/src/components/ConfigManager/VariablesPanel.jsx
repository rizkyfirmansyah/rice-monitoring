import React, { useState } from 'react';
import { Eye, EyeOff, X } from 'lucide-react';
import { cn } from '@/lib/utils';

/**
 * System & API Config (.env) editor — matches the classic Config Manager card layout:
 * blue section titles, per-variable cards, Show for secrets, type badge, red delete.
 */
export default function VariablesPanel({
  categorized,
  getGroupId,
  editing,
  getVariableInfo,
  handleChange,
  handleDelete,
}) {
  const [revealedSensitiveKeys, setRevealedSensitiveKeys] = useState(() => ({}));

  const toggleSensitiveReveal = (key) => {
    setRevealedSensitiveKeys((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  return (
    <div className="space-y-8">
      {Object.keys(categorized).map((category) => {
        const keys = categorized[category];
        if (keys.length === 0) return null;

        return (
          <section key={category} id={getGroupId(category)} className="scroll-mt-28">
            <h3 className="mb-4 flex items-center gap-2 border-b-2 border-slate-200 pb-2 text-base font-semibold text-blue-600">
              {category}
              <span className="text-sm font-normal text-slate-500">({keys.length})</span>
            </h3>

            <div className="flex flex-col gap-4">
              {keys.map((key) => {
                const info = getVariableInfo(key);
                const label = info.display_name || key;
                const value = editing[key] ?? '';
                const isSensitive = Boolean(info.sensitive);
                const revealed = !!revealedSensitiveKeys[key];
                const placeholder =
                  info.default || `Enter ${String(label).toLowerCase().replace(/_/g, ' ')}`;

                return (
                  <div
                    key={key}
                    className="rounded-md border border-slate-200 bg-[#f8f9fa] p-4 transition-shadow hover:border-blue-400 hover:shadow-sm"
                  >
                    <div className="mb-2 flex items-start justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <label
                          htmlFor={`env-${key}`}
                          className="block text-xs font-semibold text-slate-800"
                        >
                          {label}
                          {info.required ? <span className="ml-0.5 text-red-500">*</span> : null}
                        </label>
                        {info.description ? (
                          <p className="mt-1 whitespace-pre-line text-xs italic leading-relaxed text-slate-500">
                            {info.description}
                          </p>
                        ) : null}
                      </div>
                      <button
                        type="button"
                        onClick={() => handleDelete(key)}
                        className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded bg-red-500 text-sm font-bold leading-none text-white hover:bg-red-600"
                        title={`Delete ${label}`}
                        aria-label={`Delete ${label}`}
                      >
                        <X className="h-3.5 w-3.5" strokeWidth={2.5} />
                      </button>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        id={`env-${key}`}
                        type={isSensitive && !revealed ? 'password' : 'text'}
                        className={cn(
                          'min-w-0 flex-1 rounded border border-slate-300 bg-white px-3 py-2.5 text-xs text-slate-800',
                          'placeholder:text-slate-400',
                          'focus:border-blue-500 focus:outline-none focus:ring-[3px] focus:ring-blue-500/10',
                        )}
                        value={value}
                        onChange={(e) => handleChange(key, e.target.value)}
                        placeholder={placeholder}
                        autoComplete="off"
                        spellCheck={false}
                      />
                      {isSensitive ? (
                        <button
                          type="button"
                          className="inline-flex h-[38px] shrink-0 items-center gap-1.5 rounded border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 hover:bg-slate-50"
                          onClick={() => toggleSensitiveReveal(key)}
                          aria-pressed={revealed}
                          aria-label={revealed ? 'Hide value' : 'Show value'}
                        >
                          {revealed ? (
                            <>
                              <EyeOff className="h-3.5 w-3.5" />
                              Hide
                            </>
                          ) : (
                            <>
                              <Eye className="h-3.5 w-3.5" />
                              Show
                            </>
                          )}
                        </button>
                      ) : null}
                      <span className="inline-flex shrink-0 rounded bg-slate-200 px-2 py-1 text-xs text-slate-600">
                        {info.type || 'string'}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        );
      })}
    </div>
  );
}
