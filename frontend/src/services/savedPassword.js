// Passwords kept by the browser's own password manager (Credential Management API, Chrome/Edge).
// The app never stores a password itself. Other browsers simply skip both steps.
const supported = () =>
  typeof window !== 'undefined' && 'PasswordCredential' in window && Boolean(navigator.credentials);

// The password this browser has saved for `username`, or '' if there is none.
// With several saved accounts the browser asks which one to use; a different account is ignored.
export async function getSavedPassword(username) {
  if (!supported()) return '';
  try {
    const saved = await navigator.credentials.get({ password: true, mediation: 'optional' });
    const matches = saved?.type === 'password' && saved.id.toLowerCase() === username.toLowerCase();
    return matches ? saved.password || '' : '';
  } catch {
    return '';
  }
}

// Offer to save a password that has just worked; the browser asks the user first.
export async function offerToSavePassword(username, password) {
  if (!supported()) return;
  try {
    await navigator.credentials.store(new window.PasswordCredential({ id: username, password }));
  } catch { /* saving is optional */ }
}
