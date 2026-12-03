# Setting up the Portal

This turns the Portal into an always-on dashboard. Tested on a **Portal (2nd Gen)** with the community
home-screen app and **[OpenPortal](https://openportal.cc)**, which manages the Portal from Chrome over USB
and gives you a screen view and a terminal.

> Do this while the Portal is plugged into your computer by USB. Once it's set up, it doesn't need the computer again.
> Replace `192.168.1.10:8090` with your dashboard's address throughout.

Run the commands below in the **OpenPortal → Terminal** page, one at a time.

---

## 1. Keep the screen on

Once step 3 is done, the dashboard keeps the screen on by itself (it uses the browser's Screen Wake Lock,
which only works on secure pages). This also works after restarts.

As a backup, set the longest screen timeout. The Portal ignores "stay awake while charging", and this setting
may not survive a restart, which is why the wake lock matters:

```sh
settings put system screen_off_timeout 2147483647
```

## 2. Stop the photo frame taking over

The home-screen app's photo frame is a screensaver. Turn it off:

```sh
settings put secure screensaver_enabled 0
```

## 3. Allow the microphone (talk to visitors) and the chime without a tap

Browsers only allow the microphone on secure (`https://`) pages, and `chrome://flags` is blocked on the Portal.
Instead, give the browser startup settings through its command-line file. This trusts **only** your
dashboard's address, and lets sound play without a tap first:

```sh
echo "_ --unsafely-treat-insecure-origin-as-secure=http://192.168.1.10:8090 --autoplay-policy=no-user-gesture-required" > /data/local/tmp/chrome-command-line
```

```sh
chmod 644 /data/local/tmp/chrome-command-line
```

```sh
am set-debug-app --persistent org.chromium.chrome
```

```sh
am force-stop org.chromium.chrome
```

Open the dashboard, tap the doorbell tile and press **🎤**. The address bar now shows a microphone icon
instead of "Not secure". Allow the microphone the first time it asks.
Also check the Portal's physical **mic/camera privacy switch** isn't on.

**Undo:**

```sh
rm /data/local/tmp/chrome-command-line; am clear-debug-app
```

## 4. Open the dashboard by itself after a restart

1. Open **F-Droid** on the Portal and install **Termux** and **Termux:Boot**.
   The first time, allow F-Droid to install apps when it asks ("Allow from this source").
2. Open **Termux** once (it sets itself up) and **Termux:Boot** once (Android requires this before it can run at boot).
3. **Settings → Apps → Termux → Display over other apps → Allow.** Without this, Android won't let it open the browser after a restart.
4. In **Termux**, create the startup script (change the address on the `DASHBOARD=` line):

   ```sh
   mkdir -p ~/.termux/boot
   curl -o ~/.termux/boot/start-dashboard https://raw.githubusercontent.com/<you>/<repo>/main/extras/termux-boot/start-dashboard
   nano ~/.termux/boot/start-dashboard      # set DASHBOARD=http://192.168.1.10:8090
   chmod +x ~/.termux/boot/start-dashboard
   ```

   (Or copy [`extras/termux-boot/start-dashboard`](../extras/termux-boot/start-dashboard) in by hand.)
5. Test it now: `sh ~/.termux/boot/start-dashboard` should open the dashboard.
6. Restart the Portal (`reboot` in OpenPortal's terminal). The dashboard should open by itself within a minute or two.

After a restart the address bar shows until someone taps the screen once. Browsers only allow full screen
after a tap. Everything else works without it.

---

## Opening the dashboard by hand

From OpenPortal's terminal:

```sh
am start -a android.intent.action.VIEW -d http://192.168.1.10:8090/ org.chromium.chrome
```

Or tap **Browser** on the Portal's home screen.

To exit full screen: swipe down from the top edge and tap **Back**.
