import React from "react";

export default function PipelineModal({
    title,
    children,
    actions,
    onClose,
    closeOnBackdrop = true,
    disableBackdropClose = false,
    className = "",
}) {

    return (
        <div
            className="pipeline-modal-backdrop"
            onClick={(event) => {
                if (!closeOnBackdrop || disableBackdropClose) return;
                if (event.target === event.currentTarget) onClose?.();
            }}
            role="presentation"
        >
            <div className={`pipeline-modal ${className}`} role="dialog" aria-modal="true" aria-label={title}>
                {title? <div className="pipeline-modal-title">{title}</div> : null} 

                <div className="pipeline-modal-body">{children}</div>

                {actions ? <div className="pipeline-modal-actions">{actions}</div> : null}
            </div>
        </div>
    );
}

export function ModalSection({ children }) {
    return <div className="pipeline-modal-section">{children}</div>;
}

export function ModalSubtext({ children }) {
    return <div className="pipeline-modal-subtext">{children}</div>;
}

export function ModalPills({ children }) {
    return <div className="pipeline-modal-pills">{children}</div>;
}

export function ModalPill({ children, variant }) {
  // variant: "supported" | "unsupported" | "muted" | undefined
  const cls = variant ? `pipeline-modal-pill ${variant}` : 'pipeline-modal-pill';
  return <span className={cls}>{children}</span>;
}