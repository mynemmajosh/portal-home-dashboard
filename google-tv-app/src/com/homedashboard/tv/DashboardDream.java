package com.homedashboard.tv;

import android.service.dreams.DreamService;
import android.webkit.WebView;

/** The dashboard as the TV's screensaver. Any remote button wakes the TV as normal. */
public class DashboardDream extends DreamService {
    private WebView web;

    @Override
    public void onAttachedToWindow() {
        super.onAttachedToWindow();
        setInteractive(false);
        setFullscreen(true);
        setScreenBright(true);
        web = Dash.makeWebView(this, Dash.baseUrl(this) + "/?tv=1", null);
        setContentView(web);
        Dash.startDoorbellService(this);
    }

    @Override
    public void onDreamingStarted() {
        super.onDreamingStarted();
        Dash.showing = true;
    }

    @Override
    public void onDreamingStopped() {
        Dash.showing = false;
        super.onDreamingStopped();
    }

    @Override
    public void onDetachedFromWindow() {
        Dash.showing = false;
        if (web != null) web.destroy();
        web = null;
        super.onDetachedFromWindow();
    }
}
