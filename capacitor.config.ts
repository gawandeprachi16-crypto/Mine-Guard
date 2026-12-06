import type { CapacitorConfig } from '@capacitor/cli';

// ---------------------------------------------------------------------------
// MineGuard Android shell
//
// This app does NOT bundle its own copy of the frontend and does NOT talk to
// a different backend. It points the native WebView straight at your one
// deployed Flask server, so web, PWA, and this Android app are all the same
// application hitting the same /api/* endpoints and the same database -
// exactly like opening the PWA in a mobile browser, just packaged as an app.
//
// IMPORTANT: replace the URL below with your real deployed HTTPS MineGuard
// URL before building a release APK. See CAPACITOR_ANDROID.md for local
// emulator/dev testing options.
// ---------------------------------------------------------------------------
const config: CapacitorConfig = {
  appId: 'com.mineguard.app',
  appName: 'MineGuard',
  webDir: 'www',
  server: {
    // TODO: set this to your deployed MineGuard URL, e.g. https://mineguard.yourdomain.com
    url: 'https://REPLACE-WITH-YOUR-DEPLOYED-MINEGUARD-URL',
    cleartext: false, // keep false in production - only relax for local http testing, see docs
    allowNavigation: [
      // add any additional hosts here if you ever redirect through one (e.g. an OAuth provider)
    ],
  },
  android: {
    allowMixedContent: false,
  },
};

export default config;
