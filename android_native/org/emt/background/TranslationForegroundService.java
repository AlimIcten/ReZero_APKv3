package org.emt.background;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;

/** Foreground lifetime for the Python translation thread in this same process. */
public final class TranslationForegroundService extends Service {
    private static final String CHANNEL = "emt_translation_progress";
    private static final int NOTIFICATION = 1001;
    private static String owner;
    private static String state = "stopped";
    private static TranslationForegroundService instance;
    private String serviceOwner;

    public static synchronized void begin(Context context, String token) {
        if (owner != null) {
            throw new IllegalStateException("A translation already owns the service");
        }
        owner = token;
        state = "starting";
        try {
            Intent intent = new Intent(context, TranslationForegroundService.class);
            intent.putExtra("owner", token);
            context.startForegroundService(intent);
        } catch (RuntimeException error) {
            owner = null;
            state = "stopped";
            throw error;
        }
    }

    public static synchronized String getState(String token) {
        return token.equals(owner) ? state : "stopped";
    }

    public static void finish(Context context, String token) {
        synchronized (TranslationForegroundService.class) {
            if (!token.equals(owner)) {
                return;
            }
            owner = null;
            state = "stopped";
        }
        // Keep lifecycle operations on Android's main thread. Check the token
        // again when delivered so an old worker cannot stop a newer job.
        new Handler(Looper.getMainLooper()).post(() -> {
            synchronized (TranslationForegroundService.class) {
                if (owner != null) {
                    return;
                }
                if (instance != null) {
                    instance.stopForeground(STOP_FOREGROUND_REMOVE);
                    instance.stopSelf();
                }
            }
        });
    }

    private void promoteToForeground() {
        NotificationManager manager = getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(
                CHANNEL, "Çeviri İlerlemesi", NotificationManager.IMPORTANCE_LOW));
        Intent launch = getPackageManager().getLaunchIntentForPackage(getPackageName());
        Notification.Builder builder = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(getApplicationInfo().icon)
                .setContentTitle("EMT Translator")
                .setContentText("Çeviri hazırlanıyor…")
                .setOnlyAlertOnce(true).setOngoing(true);
        if (launch != null) {
            builder.setContentIntent(PendingIntent.getActivity(this, 0, launch,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE));
        }
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIFICATION, builder.build(),
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        } else {
            startForeground(NOTIFICATION, builder.build());
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        synchronized (TranslationForegroundService.class) {
            instance = this;
        }
        try {
            promoteToForeground();
        } catch (RuntimeException error) {
            synchronized (TranslationForegroundService.class) {
                state = "failed";
            }
            stopSelf();
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        boolean valid = false;
        synchronized (TranslationForegroundService.class) {
            String token = intent == null ? null : intent.getStringExtra("owner");
            if (owner == null || !owner.equals(token) || "failed".equals(state)) {
                stopSelf(startId);
            } else {
                serviceOwner = token;
                state = "running";
                valid = true;
            }
        }
        if (valid) {
            try {
                promoteToForeground();
            } catch (RuntimeException error) {
                synchronized (TranslationForegroundService.class) {
                    state = "failed";
                }
                stopSelf(startId);
            }
        }
        // A process death leaves the existing checkpoint; never restart an API
        // job without an explicit user action or persist any key in an Intent.
        return START_NOT_STICKY;
    }

    // Signature added in API 35; deliberately no @Override so SDK 34 can build.
    public void onTimeout(int startId, int foregroundServiceType) {
        synchronized (TranslationForegroundService.class) {
            state = "timeout";
        }
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    @Override
    public void onDestroy() {
        synchronized (TranslationForegroundService.class) {
            if (instance == this) {
                instance = null;
                if (serviceOwner != null && serviceOwner.equals(owner)
                        && !"failed".equals(state) && !"timeout".equals(state)) {
                    state = "stopped";
                }
            }
        }
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
