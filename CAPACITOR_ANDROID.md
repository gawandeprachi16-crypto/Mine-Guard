# MineGuard on Android (Capacitor wrapper)

This packages the **existing** MineGuard PWA as an installable Android APK.
It does not duplicate the frontend, does not talk to a separate backend, and
does not change any Flask/backend code. The Android app is a thin native
shell whose WebView loads your one deployed MineGuard URL directly — same
`/api/*` endpoints, same session cookies, same database as the web app and
browser-installed PWA.

Two files were added at the project root for this: `package.json` and
`capacitor.config.ts` (plus a placeholder `www/index.html` that Capacitor's
tooling requires to exist on disk but which is never actually shown — see the
comment in that file).

## What you need locally (not available in this sandbox)

- Node.js 18+ and npm
- Android Studio (for the SDK, platform tools, and to build/sign the APK)
- Your MineGuard backend already deployed somewhere reachable over **HTTPS**
  (a Capacitor app talking to `localhost` only works on the exact device
  running the server, so for anything beyond the emulator you need a real
  deployment — see "Local testing before you deploy" below if you're not
  there yet).

I can't run `npm install` or Android Studio/Gradle myself in this
environment (no network, no Android SDK here), so the steps below are what
you'll run on your own machine.

## 1. Set your deployed URL

Edit `capacitor.config.ts` and replace:

```ts
url: 'https://REPLACE-WITH-YOUR-DEPLOYED-MINEGUARD-URL',
```

with your real HTTPS MineGuard URL.

## 2. Install Capacitor and generate the Android project

```bash
npm install
npx cap add android
npx cap sync android
```

`cap add android` generates a full native `android/` project. Commit it —
it's your Android project going forward, not a throwaway build artifact.

## 3. Add required permissions

Open `android/app/src/main/AndroidManifest.xml` and make sure these are
present (Capacitor adds `INTERNET` by default; you need to add the rest for
the field-reporting GPS + camera features already in `app.js`):

```xml
<uses-permission android:name="android.permission.INTERNET" />
<uses-permission android:name="android.permission.ACCESS_FINE_LOCATION" />
<uses-permission android:name="android.permission.ACCESS_COARSE_LOCATION" />
<uses-permission android:name="android.permission.CAMERA" />
<uses-feature android:name="android.hardware.location.gps" android:required="false" />
<uses-feature android:name="android.hardware.camera" android:required="false" />
```

## 4. App icon / splash screen

Reuse the icons already in `static/icons/` rather than designing new ones:

```bash
npm install --save-dev @capacitor/assets
npx capacitor-assets generate --iconBackgroundColor '#13233A' --splashBackgroundColor '#13233A'
```

(Point it at `static/icons/icon-512.png` as the source icon if it asks.)

## 5. Build and test

```bash
npx cap open android
```

This opens the project in Android Studio. Run it on an emulator or a
plugged-in device first, and go through a login for each of the 7 seeded
roles to confirm the workflow behaves the same as it does in a mobile
browser.

For a signed release APK/AAB: Android Studio → **Build → Generate Signed Bundle / APK**,
create (or reuse) a keystore, and build. Keep the keystore somewhere safe —
you'll need the same one for every future update of this app.

## Known behavior differences from the browser PWA (test these specifically)

- **Geolocation**: `navigator.geolocation` (already used in `app.js` for
  issue/inspection GPS capture) generally works in a Capacitor WebView once
  the manifest permissions above are in place and the user grants the
  runtime permission prompt. If the prompt never appears on your device/Android
  version, install `@capacitor/geolocation` (`npm install @capacitor/geolocation`)
  even though the JS doesn't call it directly — adding the plugin registers the
  native permission-handling Capacitor needs to satisfy the *standard* web
  Geolocation API for the page it's hosting. Don't rewrite `app.js` to use the
  plugin's own API; the goal is to make the existing code work unchanged.
- **Camera**: the existing `<input type="file" capture="environment">`
  pattern triggers the system camera app via Android's file-chooser intent,
  which Capacitor's WebView supports out of the box — no code change needed.
- **Background Sync**: Android's embedded WebView doesn't reliably support
  the Background Sync API the way the Chrome browser app does, so
  `reg.sync.register('mineguard-sync-issues')` may silently no-op inside the
  APK. This is a known limitation, not a bug to fix by rewriting the sync
  logic — `app.js` already falls back to draining the offline queue on the
  browser `online` event (per the main README), and that path works
  identically inside the WebView. The practical effect: sync still happens
  as soon as the app is open and connectivity returns; it just won't wake up
  in the background while the app is fully closed.
- **Service worker caching**: still works for the app shell (CSS/JS/manifest)
  inside the WebView, same as in a mobile browser.

## Local testing before you deploy

If you want to try the wrapper against your Flask dev server before you have
a real HTTPS deployment:

- **Android emulator**: your machine's `localhost` is reachable from the
  emulator as `10.0.2.2`. Temporarily set `url: 'http://10.0.2.2:5060'` and
  `cleartext: true` in `capacitor.config.ts` (dev only — revert both before
  building anything you'd distribute).
- **Physical device on the same network**: use your machine's LAN IP instead
  of `10.0.2.2`, same `cleartext: true` caveat.

Switch back to your real HTTPS URL with `cleartext: false` before producing
a release build — plaintext HTTP in production would send login credentials
and session cookies unencrypted.
