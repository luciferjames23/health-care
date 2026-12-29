# Mobile App

React Native / Expo Router patient app for the Healthcare Platform.

## 1. Required Backend & Tunnel

The phone cannot reach `localhost` directly, so the backend must be running locally and exposed over HTTPS:

1. Start the backend on `127.0.0.1:8000` (e.g. `start_backend.bat` or `start.bat` from the repository root).
2. Start an HTTPS tunnel to port `8000`:
   ```bash
   ngrok http 8000
   ```
3. In `backend/.env`, make sure `TUNNEL_HOST_SUFFIXES` includes your tunnel domain (default covers `.ngrok-free.app`, `.ngrok-free.dev`, `.ngrok.io`, `.ngrok.app`, `.trycloudflare.com`) and `TUNNEL_ALLOWED_PREFIXES` includes `/api/mobile/v1`.

## 2. Install Dependencies

```bash
cd mobile
npm install
```

## 3. Environment File

Copy `mobile/.env.example` to `mobile/.env` and set your HTTPS tunnel URL:

```bash
cp .env.example .env
```

```env
EXPO_PUBLIC_API_BASE_URL=https://your-subdomain.ngrok-free.app
```

- `EXPO_PUBLIC_*` variables are bundled into the client app: **never put secrets, API keys, or tokens here**.
- `/api/mobile/v1` is appended automatically if omitted.
- Restart Expo after changing `.env`.

## 4. Run with Expo Go

Start the dev server in Expo Go mode (`--go` is required because `expo-dev-client` is installed):

```bash
npx expo start --go
```

Or using the npm scripts:

```bash
npm start
# Or with Expo's tunnel if your phone is on a different network:
npm run start:tunnel
```

Scan the QR code with **Expo Go** on Android or the Camera app on iOS.

## 5. EAS Preview Build (Android APK)

The `preview` profile in `eas.json` builds an internal-distribution Android APK:

1. Set `EXPO_PUBLIC_API_BASE_URL` in your EAS project environment for the `preview` environment (to your HTTPS backend/tunnel URL).
2. Run:
   ```bash
   eas build --platform android --profile preview
   ```

## 6. Checks

```bash
npm run typecheck
npm test
npm run lint
```
