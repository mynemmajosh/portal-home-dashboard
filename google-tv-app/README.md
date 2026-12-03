# Home Dashboard for Google TV

A small Android TV app that shows the dashboard:

- **App**: a "Home Dashboard" tile on the Google TV home screen.
- **Screensaver**: the dashboard shows whenever the TV is idle.
- **Doorbell**: when someone rings, the live doorbell (video + sound) pops up, even over other apps.
  It doesn't switch the TV on if it's in standby. Listen-only: there's no talk button on the TV.

Tested on a Chromecast HD (Google TV, Android TV 14).

## Build (Windows, no Android Studio needed)

Download and unzip into one folder (e.g. `C:\tvtools`):

| Folder | Download |
|---|---|
| `jdk\` | Eclipse Temurin **JDK 17** for Windows x64 (zip) |
| `bt\` | `https://dl.google.com/android/repository/build-tools_r35.0.1_windows.zip` |
| `pf\` | `https://dl.google.com/android/repository/platform-35_r02.zip` |

Then:

```powershell
.\build.ps1 -Url http://192.168.1.10:8090 -Tools C:\tvtools
```

This makes `HomeDashboard-tv.apk` and a signing key in `signing\`. **Keep the key**: updates must be
signed with the same key, otherwise you have to uninstall first. Don't commit it (it's in `.gitignore`).

## Install on the Chromecast

1. On the TV: **Settings → System → About**, click **Android TV OS build** 7 times.
2. **Settings → System → Developer options → Wireless debugging** → on → **Pair device with pairing code**.
3. On the PC (with `adb` from Google's platform-tools):

```powershell
adb pair <tv-ip>:<pairing-port> <code>
adb connect <tv-ip>:<port shown on the Wireless debugging screen>
adb install -r HomeDashboard-tv.apk
# Let the doorbell pop-up open over other apps
adb shell appops set com.homedashboard.tv SYSTEM_ALERT_WINDOW allow
# Make it the screensaver, after 10 minutes idle (Google TV ignores anything under 6 minutes)
adb shell settings put secure screensaver_components com.homedashboard.tv/.DashboardDream
adb shell settings put system screen_off_timeout 600000
# Open it once so the doorbell watch starts (it also starts after every restart)
adb shell am start -n com.homedashboard.tv/.MainActivity
```

**Change the dashboard address** without rebuilding:

```powershell
adb shell am start -n com.homedashboard.tv/.MainActivity --es url http://192.168.1.20:8090
```

**Back to Google's own screensaver:**

```powershell
adb shell settings put secure screensaver_components com.google.android.apps.tv.dreamx/.service.Backdrop
```

**Uninstall:** `adb uninstall com.homedashboard.tv`

## How it works

- `MainActivity` and `DashboardDream` (the screensaver) show `http://<dashboard>/?tv=1` in a WebView.
  `?tv=1` tells the page it's on a TV: sound without a tap, no "tap for full screen" tip, listen-only doorbell.
- `DoorbellService` asks `/api/state` every 2 seconds. When the ring count changes and the dashboard isn't
  already on screen, it opens `DoorbellActivity` (`?tv=1&doorbell=1`), which closes itself when the call ends.
