// Adds to app.json what must not be in git.
//
// GOOGLE_SERVICES_JSON: the path of google-services.json (Firebase), which Android needs for push notifications.
// EAS builds get it from the EAS file variable of that name (see PUSH_NOTIFICATIONS.md).
// For a local build, set it to the path of your own copy. Never commit the file.
module.exports = ({ config }) => {
  const googleServicesFile = process.env.GOOGLE_SERVICES_JSON;
  const apiBaseUrl = process.env.EXPO_PUBLIC_API_BASE_URL;
  const next = apiBaseUrl
    ? { ...config, extra: { ...config.extra, apiBaseUrl } }
    : config;
  if (!googleServicesFile) return next;
  return { ...next, android: { ...next.android, googleServicesFile } };
};
