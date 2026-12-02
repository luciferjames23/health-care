import React, { useEffect, useMemo, useRef, useState } from 'react';

/**
 * Drop-in replacement for a native <select> with a search box inside the dropdown.
 *
 * options:  [{ value: string, label: string }]
 * value:    currently selected value ('' allowed)
 * onChange: called with the selected value (not an event), like setState
 * style:    styles for the closed control, so it can match the surrounding selects
 */
export default function SearchableSelect({
  options = [],
  value = '',
  onChange,
  placeholder = 'Select…',
  searchPlaceholder = 'Search…',
  noResultsText = 'No matches found',
  style = {},
  disabled = false,
  ariaLabel,
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [highlight, setHighlight] = useState(0);
  const rootRef = useRef(null);
  const searchRef = useRef(null);
  const listRef = useRef(null);

  const selected = options.find(o => String(o.value) === String(value));

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    return options.filter(o => String(o.label).toLowerCase().includes(q));
  }, [options, query]);

  useEffect(() => {
    if (!open) return undefined;
    const handleOutside = (e) => {
      if (rootRef.current && !rootRef.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener('mousedown', handleOutside);
    return () => document.removeEventListener('mousedown', handleOutside);
  }, [open]);

  useEffect(() => {
    if (open && searchRef.current) searchRef.current.focus();
  }, [open]);

  const openDropdown = () => {
    const idx = options.findIndex(o => String(o.value) === String(value));
    setQuery('');
    setHighlight(idx >= 0 ? idx : 0);
    setOpen(true);
  };

  const toggleDropdown = () => {
    if (open) setOpen(false);
    else openDropdown();
  };

  useEffect(() => {
    if (!open || !listRef.current) return;
    const el = listRef.current.querySelector(`[data-index="${highlight}"]`);
    if (el) el.scrollIntoView({ block: 'nearest' });
  }, [highlight, open]);

  const choose = (opt) => {
    if (!opt) return;
    if (onChange) onChange(opt.value);
    setOpen(false);
  };

  const handleKeyDown = (e) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setHighlight(h => Math.min(h + 1, filtered.length - 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setHighlight(h => Math.max(h - 1, 0));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      choose(filtered[highlight]);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      setOpen(false);
    }
  };

  return (
    <div ref={rootRef} style={{ position: 'relative', width: style.width || '100%', marginTop: style.marginTop }}>
      <button
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel}
        disabled={disabled}
        onClick={toggleDropdown}
        onKeyDown={(e) => {
          if (!open && (e.key === 'ArrowDown' || e.key === 'Enter' || e.key === ' ')) {
            e.preventDefault();
            openDropdown();
          }
        }}
        style={{
          background: '#fff',
          cursor: disabled ? 'not-allowed' : 'pointer',
          textAlign: 'left',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '6px',
          ...style,
          width: '100%',
          marginTop: 0,
        }}
      >
        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: selected ? undefined : '#64748b' }}>
          {selected ? selected.label : placeholder}
        </span>
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" style={{ flexShrink: 0 }}>
          <path d="M1 3l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.5" />
        </svg>
      </button>

      {open && (
        <div
          style={{
            position: 'absolute', zIndex: 50, top: 'calc(100% + 4px)', left: 0,
            minWidth: '100%', width: 'max-content', maxWidth: '420px',
            background: '#fff', border: '1px solid #cbd5e1', borderRadius: '8px',
            boxShadow: '0 8px 24px rgba(15, 23, 42, 0.12)', padding: '6px',
          }}
        >
          <input
            ref={searchRef}
            type="text"
            value={query}
            onChange={e => { setQuery(e.target.value); setHighlight(0); }}
            onKeyDown={handleKeyDown}
            placeholder={searchPlaceholder}
            aria-label={searchPlaceholder}
            style={{
              width: '100%', height: '30px', boxSizing: 'border-box', padding: '0 8px',
              border: '1px solid #cbd5e1', borderRadius: '6px', fontSize: '12.5px', outline: 'none', marginBottom: '6px',
            }}
          />
          <div ref={listRef} role="listbox" style={{ maxHeight: '260px', overflowY: 'auto' }}>
            {filtered.length === 0 && (
              <div style={{ padding: '8px 10px', fontSize: '12px', color: '#64748b' }}>{noResultsText}</div>
            )}
            {filtered.map((opt, idx) => {
              const isSelected = String(opt.value) === String(value);
              const isActive = idx === highlight;
              return (
                <div
                  key={`${opt.value}-${idx}`}
                  data-index={idx}
                  role="option"
                  aria-selected={isSelected}
                  onMouseEnter={() => setHighlight(idx)}
                  onMouseDown={(e) => { e.preventDefault(); choose(opt); }}
                  style={{
                    padding: '7px 10px', fontSize: '12.5px', borderRadius: '5px', cursor: 'pointer', whiteSpace: 'nowrap',
                    background: isActive ? '#eff6ff' : 'transparent',
                    color: '#0f172a', fontWeight: isSelected ? 700 : 500,
                  }}
                >
                  {opt.label}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
