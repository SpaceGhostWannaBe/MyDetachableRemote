package io.github.tvcommander;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.util.Log;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.util.ArrayList;
import java.util.List;

/**
 * Runs the TV Commander server (Python, inside this app) as a foreground service, so a Plex
 * stream or a spoken message keeps playing on the TV while the phone is locked or in another app.
 * It stops itself after a long quiet spell with the app closed.
 */
public class ServerService extends Service {
    static final String ACTION_STOP = "io.github.tvcommander.STOP";
    private static final String TAG = "TVCommander";
    private static final String CHANNEL = "server";
    private static final int NOTIFICATION_ID = 1;
    private static final long CHECK_MS = 60_000;
    private static final double IDLE_STOP_SECONDS = 30 * 60;

    /** Told once the server is up (port) or failed (error). Called on the main thread. */
    interface Listener { void onServer(int port, String error); }

    private static final List<Listener> listeners = new ArrayList<>();
    private static int port;
    private static String error;
    private static boolean starting;
    static volatile boolean appVisible;

    private final Handler main = new Handler(Looper.getMainLooper());
    private WifiManager.MulticastLock multicast;
    private WifiManager.WifiLock wifi;
    private PyObject module;

    static void listen(Listener l) {
        if (port != 0 || error != null) l.onServer(port, error);
        else listeners.add(l);
    }

    static void unlisten(Listener l) { listeners.remove(l); }

    static void start(Context context) {
        Intent i = new Intent(context, ServerService.class);
        if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(i);
        else context.startService(i);
    }

    @Override
    public void onCreate() {
        super.onCreate();
        goForeground();
        WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        if (wm != null) {
            // TVs answer discovery by multicast (SSDP, mDNS), which Android drops unless asked.
            multicast = wm.createMulticastLock("tvcommander");
            multicast.setReferenceCounted(false);
            multicast.acquire();
            wifi = wm.createWifiLock(Build.VERSION.SDK_INT >= 29 ? WifiManager.WIFI_MODE_FULL_HIGH_PERF
                    : WifiManager.WIFI_MODE_FULL, "tvcommander");
            wifi.setReferenceCounted(false);
            wifi.acquire();
        }
        Speech.init(this);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            stopEverything();
            return START_NOT_STICKY;
        }
        goForeground();
        if (!starting && port == 0) {
            starting = true;
            new Thread(this::startPython, "tvcommander-start").start();
        }
        return START_NOT_STICKY;
    }

    private void startPython() {
        int p = 0;
        String err = null;
        try {
            if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
            module = Python.getInstance().getModule("tvc_android");
            p = module.callAttr("start", getFilesDir().getAbsolutePath(),
                    getCacheDir().getAbsolutePath(), 8765).toInt();
        } catch (Throwable t) {
            Log.e(TAG, "Server failed to start", t);
            err = String.valueOf(t.getMessage());
        }
        final int fp = p;
        final String fe = err;
        main.post(() -> {
            port = fp;
            error = fe;
            starting = false;
            for (Listener l : new ArrayList<>(listeners)) l.onServer(fp, fe);
            listeners.clear();
            if (fe == null) main.postDelayed(this::checkIdle, CHECK_MS);
        });
    }

    private void checkIdle() {
        if (!appVisible && module != null) {
            try {
                double idle = module.callAttr("idle_seconds").toDouble();
                if (idle > IDLE_STOP_SECONDS) {
                    Log.i(TAG, "Quiet for " + (int) idle + " s with the app closed: stopping");
                    stopEverything();
                    return;
                }
            } catch (Throwable t) {
                Log.w(TAG, "idle check failed", t);
            }
        }
        main.postDelayed(this::checkIdle, CHECK_MS);
    }

    /** Stops the server and ends the process, so the next launch starts Python afresh. */
    private void stopEverything() {
        try {
            if (module != null) module.callAttr("stop");
        } catch (Throwable ignored) {
        }
        if (Build.VERSION.SDK_INT >= 24) stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
        main.postDelayed(() -> {
            android.os.Process.killProcess(android.os.Process.myPid());
        }, 500);
    }

    private void goForeground() {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (Build.VERSION.SDK_INT >= 26 && nm != null) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, getString(R.string.channel_name),
                    NotificationManager.IMPORTANCE_LOW);
            ch.setDescription(getString(R.string.channel_description));
            nm.createNotificationChannel(ch);
        }
        int immutable = Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0;
        PendingIntent open = PendingIntent.getActivity(this, 0,
                new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), immutable);
        PendingIntent stop = PendingIntent.getService(this, 1,
                new Intent(this, ServerService.class).setAction(ACTION_STOP), immutable);
        Notification.Builder b = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(this, CHANNEL)
                : new Notification.Builder(this);
        Notification n = b.setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(getString(R.string.app_name))
                .setContentText(getString(R.string.notification_text))
                .setContentIntent(open)
                .setOngoing(true)
                .addAction(new Notification.Action.Builder(null, getString(R.string.stop), stop).build())
                .build();
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIFICATION_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
        } else {
            startForeground(NOTIFICATION_ID, n);
        }
    }

    @Override
    public void onDestroy() {
        if (multicast != null && multicast.isHeld()) multicast.release();
        if (wifi != null && wifi.isHeld()) wifi.release();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }
}
