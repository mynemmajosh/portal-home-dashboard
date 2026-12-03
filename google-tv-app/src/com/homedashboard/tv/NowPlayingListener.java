package com.homedashboard.tv;

import android.service.notification.NotificationListenerService;

/**
 * Exists only so Android lets the app see which media is playing (MediaSessionManager needs an enabled
 * notification listener). Enabled with adb, see README. It doesn't read or keep any notifications.
 */
public class NowPlayingListener extends NotificationListenerService {
}
