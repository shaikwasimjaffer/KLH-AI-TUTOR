import React from 'react';

export default function StatusBanner({ message, error, onDismiss }) {
  if (!message && !error) return null;
  return (
    <>
      {message && (
        <div
          className="banner-ok"
          style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.6rem' }}
        >
          <span>{message}</span>
          {onDismiss && (
            <button
              type="button"
              onClick={onDismiss}
              style={{ border: 0, background: 'transparent', color: 'inherit', cursor: 'pointer', fontWeight: 700 }}
              aria-label="Dismiss message"
            >
              ×
            </button>
          )}
        </div>
      )}
      {error && (
        <div
          className="banner-err"
          style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.6rem' }}
        >
          <span>{error}</span>
          {onDismiss && (
            <button
              type="button"
              onClick={onDismiss}
              style={{ border: 0, background: 'transparent', color: 'inherit', cursor: 'pointer', fontWeight: 700 }}
              aria-label="Dismiss error"
            >
              ×
            </button>
          )}
        </div>
      )}
    </>
  );
}
