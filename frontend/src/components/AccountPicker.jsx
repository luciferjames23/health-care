import React, { useState } from 'react';
import { fetchLoginAccounts } from '../services/accountSession';

// "Accounts" button for the sign-in page: picks a username. The password is always typed by the
// user or filled by their browser's password manager.
export default function AccountPicker({ onSelect, disabled = false }) {
  const [open, setOpen] = useState(false);
  const [accounts, setAccounts] = useState(null);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');

  const toggle = async () => {
    if (open) {
      setOpen(false);
      return;
    }
    setOpen(true);
    setSearch('');
    setError('');
    if (accounts) return;
    try {
      setAccounts(await fetchLoginAccounts());
    } catch (err) {
      setError(err.message);
    }
  };

  const term = search.trim().toLowerCase();
  const matches = (accounts || []).filter(a =>
    `${a.username} ${a.name} ${a.role}`.toLowerCase().includes(term));

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', marginTop: '-8px' }}>
      <button
        type="button"
        id="accounts-btn"
        onClick={toggle}
        disabled={disabled}
        aria-expanded={open}
        style={{
          alignSelf: 'center', height: '32px', padding: '0 16px', borderRadius: '8px',
          border: '1px solid #cbd5e1', background: '#ffffff', color: '#334155',
          fontSize: '12.5px', fontWeight: 600, cursor: disabled ? 'not-allowed' : 'pointer'
        }}
      >
        {open ? 'Hide accounts' : 'Accounts'}
      </button>

      {open && (
        <div style={{ border: '1px solid #e2e8f0', borderRadius: '10px', overflow: 'hidden' }}>
          {error && <div role="alert" style={{ padding: '12px', fontSize: '12.5px', color: '#b91c1c' }}>{error}</div>}
          {!error && !accounts && <div style={{ padding: '12px', fontSize: '12.5px', color: '#64748b' }}>Loading accounts…</div>}
          {accounts && (
            <>
              <input
                type="search"
                value={search}
                onChange={e => setSearch(e.target.value)}
                placeholder={`Search ${accounts.length} accounts`}
                aria-label="Search accounts"
                autoComplete="off"
                style={{
                  width: '100%', boxSizing: 'border-box', height: '36px', padding: '0 12px', border: 0,
                  borderBottom: '1px solid #e2e8f0', fontSize: '12.5px', color: '#0f172a', background: '#f8fafc'
                }}
              />
              <div style={{ maxHeight: '220px', overflowY: 'auto' }}>
                {matches.map(a => (
                  <button
                    key={a.username}
                    type="button"
                    onClick={() => { setOpen(false); onSelect(a.username); }}
                    style={{
                      display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '10px',
                      width: '100%', padding: '8px 12px', border: 0, borderBottom: '1px solid #f1f5f9',
                      background: '#ffffff', textAlign: 'left', cursor: 'pointer'
                    }}
                  >
                    <span style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
                      <span style={{ display: 'block', fontSize: '12.5px', fontWeight: 600, color: '#0f172a' }}>{a.name}</span>
                      <span style={{ display: 'block', fontSize: '11.5px', color: '#64748b' }}>{a.username}</span>
                    </span>
                    <span style={{ flexShrink: 0, fontSize: '11px', color: '#0f766e' }}>{a.role}</span>
                  </button>
                ))}
                {matches.length === 0 && <div style={{ padding: '12px', fontSize: '12.5px', color: '#64748b' }}>No matching accounts.</div>}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
