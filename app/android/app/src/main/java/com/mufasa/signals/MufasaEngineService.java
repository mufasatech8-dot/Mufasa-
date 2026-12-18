package com.mufasa.signals;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;

import androidx.core.app.NotificationCompat;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

public class MufasaEngineService extends Service {
    private static final String CHANNEL_ID = "mufasa_engine";
    private static final int NOTIFICATION_ID = 7311;

    @Override public void onCreate() {
        super.onCreate();
        createChannel();
        Notification notification = new NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("MUFASA Signal Engine")
            .setContentText("Market scanner is running on this phone")
            .setSmallIcon(com.mufasa.signals.R.mipmap.ic_launcher)
            .setOngoing(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .build();
        startForeground(NOTIFICATION_ID, notification);
        android.util.Log.i("MUFASA", "Foreground service created; starting embedded Python engine");
        new Thread(() -> {
            try {
                if (!Python.isStarted()) {
                    android.util.Log.i("MUFASA", "Starting Chaquopy runtime");
                    Python.start(new AndroidPlatform(getApplicationContext()));
                }
                android.util.Log.i("MUFASA", "Chaquopy runtime ready; loading mufasa_android");
                PyObject module = Python.getInstance().getModule("mufasa_android");
                PyObject result = module.callAttr("start", getFilesDir().getAbsolutePath());
                android.util.Log.i("MUFASA", "Embedded engine start result: " + result);
            } catch (Throwable e) {
                android.util.Log.e("MUFASA", "Embedded engine bootstrap FAILED", e);
                stopSelf();
            }
        }, "mufasa-python-bootstrap").start();
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel channel = new NotificationChannel(
                CHANNEL_ID, "MUFASA background scanner", NotificationManager.IMPORTANCE_LOW);
            getSystemService(NotificationManager.class).createNotificationChannel(channel);
        }
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        return START_STICKY;
    }

    @Override public void onDestroy() {
        try {
            if (Python.isStarted()) Python.getInstance().getModule("mufasa_android").callAttr("stop");
        } catch (Exception e) {
            android.util.Log.w("MUFASA", "Engine shutdown warning", e);
        }
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
