import React, { useState, useEffect } from 'react';
import { fetchLoginAccounts } from '../services/accountSession';

const rank = (account) => {
  const role = account.role?.toLowerCase() || '';
  if (role === 'radiologist') return 0;
  if (role === 'admin') return 1;
  return 2;
};

// "Demo Accounts & Quick Fill" panel for the sign-in page. Hidden wherever the backend does not
// offer the account list (LOGIN_ACCOUNT_LIST off, production, or another computer).
export default function AccountPicker({ onSelect, selectedUsername = '', disabled = false }) {
  const [accounts, setAccounts] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let isMounted = true;
    fetchLoginAccounts()
      .then(list => { if (isMounted) setAccounts([...list].sort((a, b) => rank(a) - rank(b))); })
      .catch(err => { if (isMounted) setError(err.message); });
    return () => { isMounted = false; };
  }, []);

  if (accounts && accounts.length === 0) return null;

  const selected = selectedUsername.trim().toLowerCase();

  return (
    <details style={{
      border: '1px dashed #cbd5e1',
      borderRadius: '10px',
      padding: '10px 14px',
      background: '#ffffff',
      color: '#64748b',
      fontSize: '12px'
    }}>
      <summary style={{
        cursor: 'pointer',
        fontWeight: 600,
        color: '#475569',
        userSelect: 'none',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between'
      }}>
        <span>Demo Accounts &amp; Quick Fill</span>
        <span style={{ fontSize: '10.5px', color: '#0284c7', background: '#f0f9ff', padding: '2px 8px', borderRadius: '12px', border: '1px solid #e0f2fe' }}>
          {error ? 'unavailable' : accounts ? `${accounts.length} accounts available` : 'loading accounts...'}
        </span>
      </summary>

      <div style={{ marginTop: '10px', display: 'flex', flexDirection: 'column', gap: '8px' }}>
        {error
          ? <div role="alert" style={{ color: '#b91c1c' }}>{error}</div>
          : <div style={{ fontSize: '11px' }}>Click any profile to auto-fill credentials for quick validation:</div>}
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', maxHeight: '160px', overflowY: 'auto', paddingRight: '4px' }}>
          {(accounts || []).map(a => {
            const isSelected = selected === a.username.toLowerCase();
            return (
              <button
                key={a.username}
                type="button"
                title={a.username}
                disabled={disabled}
                onClick={() => onSelect(a.username)}
                style={{
                  minHeight: '28px',
                  padding: '0 10px',
                  borderRadius: '14px',
                  border: isSelected ? '1.5px solid #0d9488' : '1px solid #e2e8f0',
                  background: isSelected ? '#f0fdfa' : '#f8fafc',
                  cursor: disabled ? 'not-allowed' : 'pointer',
                  fontSize: '11.5px',
                  color: isSelected ? '#0f766e' : '#334155',
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: '4px',
                  transition: 'all 0.15s',
                  fontWeight: isSelected ? 600 : 400
                }}
              >
                <span style={{ fontWeight: 600 }}>{a.role}</span>
                <span style={{ color: '#64748b' }}>· {a.name}</span>
              </button>
            );
          })}
        </div>
      </div>
    </details>
  );
}
