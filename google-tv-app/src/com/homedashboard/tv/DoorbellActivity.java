package com.homedashboard.tv;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.WindowManager;
import android.webkit.WebView;

/** Live doorbell pop-up over whatever is on the TV. Closes when the call ends, or with Back. */
public class DoorbellActivity extends Activity {
    private WebView web;
    private final Handler handler = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        web = Dash.makeWebView(this, Dash.baseUrl(this) + "/?tv=1&doorbell=1", new Runnable() {
            @Override public void run() { finish(); }
        });
        setContentView(web);
        web.requestFocus();   // so the remote's OK button reaches the page (talk through the Portal)
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        // Safety net in case the page can't close itself
        handler.postDelayed(new Runnable() {
            @Override public void run() { finish(); }
        }, 3 * 60 * 1000);
    }

    @Override
    protected void onResume() {
        super.onResume();
        Dash.showing = true;
    }

    @Override
    protected void onPause() {
        android.util.Log.i("HomeDash", "doorbell pop-up paused (finishing=" + isFinishing() + ")");
        Dash.showing = false;
        super.onPause();
        finish();   // leaving the pop-up ends it
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        web.destroy();
        super.onDestroy();
    }
}
