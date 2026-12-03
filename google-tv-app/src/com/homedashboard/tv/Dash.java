package com.homedashboard.tv;

import android.annotation.SuppressLint;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

/** Shared bits: the dashboard address and a WebView set up to show it. */
final class Dash {
    private Dash() {}

    /** True while the dashboard is on screen (app or screensaver): the page shows the doorbell itself then. */
    static volatile boolean showing = false;

    static String baseUrl(Context c) {
        SharedPreferences p = c.getSharedPreferences("dash", Context.MODE_PRIVATE);
        String url = p.getString("url", c.getString(R.string.default_url));
        while (url.endsWith("/")) url = url.substring(0, url.length() - 1);
        return url;
    }

    /** Save a new address passed with: am start -n com.homedashboard.tv/.MainActivity --es url http://… */
    static void saveUrlFrom(Context c, Intent i) {
        if (i == null) return;
        String url = i.getStringExtra("url");
        if (url != null && (url.startsWith("http://") || url.startsWith("https://"))) {
            c.getSharedPreferences("dash", Context.MODE_PRIVATE).edit().putString("url", url).apply();
        }
    }

    static void startDoorbellService(Context c) {
        try {
            Intent s = new Intent(c, DoorbellService.class);
            if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(s); else c.startService(s);
        } catch (Exception ignored) {
            // Android can refuse to start it from some places; it also starts at boot and when the app opens
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    static WebView makeWebView(Context c, final String url, final Runnable onClose) {
        final WebView web = new WebView(c);
        web.setBackgroundColor(Color.BLACK);
        web.setFocusable(true);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);   // doorbell chime and live sound without a tap
        s.setCacheMode(WebSettings.LOAD_NO_CACHE);
        final Handler main = new Handler(Looper.getMainLooper());
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError err) {
                // Dashboard server not reachable (e.g. after a power cut): try again shortly
                if (req.isForMainFrame()) {
                    view.loadData("<body style='background:#000;color:#888;font:28px sans-serif;"
                            + "display:flex;align-items:center;justify-content:center;height:90vh'>"
                            + "Waiting for the dashboard server…</body>", "text/html; charset=utf-8", null);
                    main.postDelayed(new Runnable() {
                        @Override public void run() { view.loadUrl(url); }
                    }, 15000);
                }
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                return false;   // stay inside the app
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(PermissionRequest request) {
                request.deny();   // no microphone or camera on the TV
            }

            @Override
            public boolean onConsoleMessage(android.webkit.ConsoleMessage m) {
                android.util.Log.i("HomeDash", "page: " + m.message());
                return true;
            }
        });
        web.addJavascriptInterface(new Object() {
            @JavascriptInterface
            public void close() {
                android.util.Log.i("HomeDash", "page asked to close");
                if (onClose != null) main.post(onClose);
            }
        }, "TVApp");
        web.loadUrl(url);
        return web;
    }
}
