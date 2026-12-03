package com.homedashboard.tv;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * Asks the dashboard server every 2 seconds whether the doorbell has rung,
 * and opens the live doorbell pop-up when it has (unless the dashboard is already on screen).
 */
public class DoorbellService extends Service {
    private static final String CHANNEL = "doorbell";
    private volatile boolean running = false;
    private Thread worker;

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        startInForeground();
        if (!running) {
            running = true;
            worker = new Thread(new Runnable() {
                @Override public void run() { loop(); }
            }, "doorbell-watch");
            worker.start();
        }
        return START_STICKY;
    }

    private void startInForeground() {
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Doorbell watch",
                    NotificationManager.IMPORTANCE_MIN));
        }
        Notification n = new Notification.Builder(this, CHANNEL)
                .setContentTitle(getString(R.string.app_name))
                .setContentText("Watching for the doorbell")
                .setSmallIcon(R.mipmap.ic_launcher)
                .setOngoing(true)
                .build();
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(1, n);
        }
    }

    // ---- Now playing: tell the dashboard what this TV is playing (checked every ~10 s) ----
    private String lastPlaying = null;
    private long lastPlayingSent = 0;

    private void reportNowPlaying() {
        JSONObject j = new JSONObject();
        try {
            String device = android.provider.Settings.Global.getString(getContentResolver(), "device_name");
            if (device == null || device.isEmpty()) device = Build.MODEL;
            j.put("device", device);
            boolean playing = false;
            try {
                android.media.session.MediaSessionManager msm = getSystemService(android.media.session.MediaSessionManager.class);
                java.util.List<android.media.session.MediaController> list = msm.getActiveSessions(
                        new android.content.ComponentName(this, NowPlayingListener.class));
                for (android.media.session.MediaController mc : list) {
                    android.media.session.PlaybackState st = mc.getPlaybackState();
                    if (st == null || st.getState() != android.media.session.PlaybackState.STATE_PLAYING) continue;
                    if (mc.getPackageName().equals(getPackageName())) continue;   // our own doorbell sound
                    android.media.MediaMetadata md = mc.getMetadata();
                    String title = md == null ? null : md.getString(android.media.MediaMetadata.METADATA_KEY_TITLE);
                    if (title == null && md != null) title = md.getString(android.media.MediaMetadata.METADATA_KEY_DISPLAY_TITLE);
                    String artist = md == null ? null : md.getString(android.media.MediaMetadata.METADATA_KEY_ARTIST);
                    if (artist == null && md != null) artist = md.getString(android.media.MediaMetadata.METADATA_KEY_DISPLAY_SUBTITLE);
                    String app = mc.getPackageName();
                    try {
                        android.content.pm.PackageManager pm = getPackageManager();
                        app = pm.getApplicationLabel(pm.getApplicationInfo(app, 0)).toString();
                    } catch (Exception ignored) {}
                    j.put("playing", true).put("app", app).put("title", title == null ? "" : title)
                     .put("artist", artist == null ? "" : artist);
                    playing = true;
                    break;
                }
            } catch (SecurityException notAllowed) {
                // "now playing" access not switched on (see README) – try the app-in-use fallback below
            }
            if (!playing) {
                // Some apps (e.g. Viu) don't say what's playing: show the TV app that's open instead
                String app = foregroundTvApp();
                if (app != null) { j.put("playing", true).put("app", app).put("title", "").put("artist", ""); playing = true; }
            }
            if (!playing) j.put("playing", false);
            String key = j.toString();
            long now = System.currentTimeMillis();
            if (key.equals(lastPlaying) && now - lastPlayingSent < 60000) return;   // unchanged: refresh every minute
            HttpURLConnection c = (HttpURLConnection) new URL(Dash.baseUrl(this) + "/api/nowplaying").openConnection();
            c.setConnectTimeout(5000); c.setReadTimeout(5000);
            c.setRequestMethod("POST"); c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            c.getOutputStream().write(key.getBytes("UTF-8"));
            android.util.Log.i("HomeDash", "now playing sent: " + key + " -> " + c.getResponseCode());
            c.disconnect();
            lastPlaying = key; lastPlayingSent = now;
        } catch (Exception e) {
            android.util.Log.i("HomeDash", "now playing failed: " + e);   // dashboard server down – try again next time
        }
    }

    /** Name of the TV app on screen (a real app with a home-screen tile), or null. Needs usage access (README). */
    private String foregroundTvApp() {
        try {
            android.app.usage.UsageStatsManager usm = getSystemService(android.app.usage.UsageStatsManager.class);
            long now = System.currentTimeMillis();
            android.app.usage.UsageEvents ev = usm.queryEvents(now - 24 * 60 * 60 * 1000L, now);
            android.app.usage.UsageEvents.Event e = new android.app.usage.UsageEvents.Event();
            // Which apps still have a resumed screen, and when it came up (system pop-ups come and go on top)
            java.util.Map<String, Long> resumed = new java.util.HashMap<>();
            int count = 0;
            while (ev.hasNextEvent()) {
                ev.getNextEvent(e);
                count++;
                int t = e.getEventType();
                if (t == android.app.usage.UsageEvents.Event.ACTIVITY_RESUMED) resumed.put(e.getPackageName(), e.getTimeStamp());
                else if (t == android.app.usage.UsageEvents.Event.ACTIVITY_PAUSED
                        || t == android.app.usage.UsageEvents.Event.ACTIVITY_STOPPED) resumed.remove(e.getPackageName());
            }
            android.os.PowerManager power = getSystemService(android.os.PowerManager.class);
            if (power != null && !power.isInteractive()) return null;              // TV off / standby
            android.content.pm.PackageManager pm = getPackageManager();
            String best = null; long bestAt = 0;
            for (java.util.Map.Entry<String, Long> r : resumed.entrySet()) {
                String pkg = r.getKey();
                if (pkg.equals(getPackageName()) || pkg.contains("launcher")) continue;
                if (pm.getLeanbackLaunchIntentForPackage(pkg) == null) continue;     // settings, system bits
                if (r.getValue() > bestAt) { best = pkg; bestAt = r.getValue(); }
            }
            if (best == null) return null;
            return pm.getApplicationLabel(pm.getApplicationInfo(best, 0)).toString();
        } catch (Exception notAllowed) {
            android.util.Log.i("HomeDash", "now playing: app-in-use check failed: " + notAllowed);
            return null;
        }
    }

    private void loop() {
        long last = -1;
        int tick = 0;
        while (running) {
            if (tick++ % 5 == 0) reportNowPlaying();
            try {
                JSONObject s = readState();
                long ring = s.getLong("ring_id");
                // A real ring is recent; a server restart resets the count without one, so ignore that
                boolean fresh = !s.has("now")
                        || (s.getDouble("ring_time") > 0 && s.getDouble("now") - s.getDouble("ring_time") < 30);
                if (last >= 0 && ring != last && fresh) onRing();
                last = ring;
                Thread.sleep(2000);
            } catch (InterruptedException e) {
                return;
            } catch (Exception e) {
                try { Thread.sleep(10000); } catch (InterruptedException ie) { return; }   // server down: wait
            }
        }
    }

    private JSONObject readState() throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(Dash.baseUrl(this) + "/api/state").openConnection();
        c.setConnectTimeout(5000);
        c.setReadTimeout(5000);
        c.setUseCaches(false);
        try (BufferedReader r = new BufferedReader(new InputStreamReader(c.getInputStream(), "UTF-8"))) {
            StringBuilder sb = new StringBuilder();
            String line;
            while ((line = r.readLine()) != null) sb.append(line);
            return new JSONObject(sb.toString());
        } finally {
            c.disconnect();
        }
    }

    private void onRing() {
        if (Dash.showing) return;                       // the dashboard on screen pops up the doorbell itself
        PowerManager pm = getSystemService(PowerManager.class);
        if (pm != null && !pm.isInteractive()) return;  // don't switch the TV on
        Intent i = new Intent(this, DoorbellActivity.class);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_USER_ACTION);
        try {
            startActivity(i);
        } catch (Exception ignored) {
            // Needs "display over other apps" (see README)
        }
    }

    @Override
    public void onDestroy() {
        running = false;
        if (worker != null) worker.interrupt();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
