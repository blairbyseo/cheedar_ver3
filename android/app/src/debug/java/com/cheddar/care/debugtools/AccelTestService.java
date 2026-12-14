package com.cheddar.care.debugtools;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.media.AudioManager;
import android.media.ToneGenerator;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.PowerManager;
import android.os.SystemClock;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.util.Log;

import androidx.core.app.NotificationCompat;
import androidx.core.app.ServiceCompat;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileWriter;
import java.io.IOException;

/**
 * 디버그 빌드 전용 — 가속도·조도 센서 원값을 파일로 남기는 실험 도구. 출시 앱에는 들어가지 않는다.
 *
 * 수면 측정(SleepSensors)과 똑같이 SENSOR_DELAY_NORMAL + PARTIAL_WAKE_LOCK 으로 받는다.
 * 30초·10초 칸 계산은 PC 에서 같은 원값으로 둘 다 한다.
 *
 * 시작: adb shell am start-foreground-service -n com.cheddar.care.debug/com.cheddar.care.debugtools.AccelTestService
 *        --es plan "walk:120,lie:120,desk:120" --ei gap 30 --ei delay 20
 * 진동: 구간 시작 = 길게 1번, 구간 끝 = 짧게 2번, 전체 끝 = 짧게 3번.
 * 삐 소리: cue 조건(기본 C2,C3)에서 시작 후 15·45·75·105초.
 * 파일: files/accel_test/run_<시각>.csv — "A,ns,x,y,z" / "L,ns,lux" / "M,ns,라벨,start|end" / "B,ns,라벨"(삐)
 */
public class AccelTestService extends Service implements SensorEventListener {

    private static final String TAG = "AccelTest";
    private static final String CHANNEL = "accel_test";

    private HandlerThread thread;
    private Handler handler;
    private PowerManager.WakeLock wakeLock;
    private BufferedWriter out;
    private SensorManager sm;

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (thread != null) return START_NOT_STICKY; // 이미 진행 중
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "가속도 실험", NotificationManager.IMPORTANCE_LOW));
        Notification n = new NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_menu_compass)
            .setContentTitle("가속도 실험 기록 중").setOngoing(true).build();
        int type = Build.VERSION.SDK_INT >= 34 ? ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE : 0;
        ServiceCompat.startForeground(this, 7301, n, type);

        String plan = intent != null && intent.getStringExtra("plan") != null ? intent.getStringExtra("plan") : "walk:120,lie:120,desk:120";
        int gap = intent != null ? intent.getIntExtra("gap", 30) : 30;
        int delay = intent != null ? intent.getIntExtra("delay", 20) : 20;
        // 삐 소리를 낼 조건과 시각(조건 시작 후 초). C3 에서는 이 소리에 맞춰 뒤척인다 → 뒤척인 시각 정답
        String cue = intent != null && intent.getStringExtra("cue") != null ? intent.getStringExtra("cue") : "C2,C3";
        java.util.Set<String> cueSet = new java.util.HashSet<>(java.util.Arrays.asList(cue.split(",")));
        // cueAt: 삐 시각(초, 쉼표). 기본 15,45,75,105. 조도 실험 L3 은 "60"
        String cueAtStr = intent != null && intent.getStringExtra("cueAt") != null ? intent.getStringExtra("cueAt") : "15,45,75,105";
        String[] cueParts = cueAtStr.split(",");
        int[] cueAt = new int[cueParts.length];
        for (int k = 0; k < cueParts.length; k++) cueAt[k] = Integer.parseInt(cueParts[k].trim());

        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "cheddar:accel-test");
        wakeLock.acquire(60 * 60 * 1000L);

        try {
            File dir = new File(getFilesDir(), "accel_test");
            dir.mkdirs();
            File f = new File(dir, "run_" + System.currentTimeMillis() + ".csv");
            out = new BufferedWriter(new FileWriter(f));
            write("# plan=" + plan + " gap=" + gap + " delay=" + delay + " model=" + Build.MODEL);
            Log.i(TAG, "기록 파일 " + f.getAbsolutePath());
        } catch (IOException e) {
            Log.e(TAG, "파일 실패", e);
            stopSelf();
            return START_NOT_STICKY;
        }

        thread = new HandlerThread("accel-test");
        thread.start();
        handler = new Handler(thread.getLooper());
        sm = (SensorManager) getSystemService(Context.SENSOR_SERVICE);
        // 수면 측정과 같은 설정
        Sensor accel = sm.getDefaultSensor(Sensor.TYPE_ACCELEROMETER);
        Sensor light = sm.getDefaultSensor(Sensor.TYPE_LIGHT);
        if (accel != null) sm.registerListener(this, accel, SensorManager.SENSOR_DELAY_NORMAL, handler);
        if (light != null) sm.registerListener(this, light, SensorManager.SENSOR_DELAY_NORMAL, handler);

        // 구간 예약
        long t = delay * 1000L;
        String[] segs = plan.split(",");
        for (int i = 0; i < segs.length; i++) {
            String[] p = segs[i].trim().split(":");
            final String label = p[0];
            int sec = Integer.parseInt(p[1]);
            // 진동 자체가 가속도에 찍히지 않게, 시작 신호(약 1.8초)는 구간 시작 1.5초 전에 끝낸다
            handler.postDelayed(() -> buzz(1), Math.max(0, t - 3300));
            handler.postDelayed(() -> mark(label, "start"), t);
            if (cueSet.contains(label))
                for (int c : cueAt)
                    if (c < sec) handler.postDelayed(() -> beep(label), t + c * 1000L);
            t += sec * 1000L;
            final boolean last = i == segs.length - 1;
            handler.postDelayed(() -> { mark(label, "end"); buzz(last ? 3 : 2); }, t);
            t += gap * 1000L;
        }
        handler.postDelayed(this::finish, t - gap * 1000L + 2000L);
        return START_NOT_STICKY;
    }

    private void mark(String label, String what) {
        write("M," + SystemClock.elapsedRealtimeNanos() + "," + label + "," + what);
        Log.i(TAG, label + " " + what);
    }

    private ToneGenerator tone;

    private void beep(String label) {
        write("B," + SystemClock.elapsedRealtimeNanos() + "," + label);
        if (tone == null) tone = new ToneGenerator(AudioManager.STREAM_ALARM, 100);
        tone.startTone(ToneGenerator.TONE_PROP_BEEP2, 400);
    }

    /** 알람 용도로 울려야 삼성 '터치 진동' 약화(0.7배)·무음 모드에 안 걸린다. 소리도 같이 낸다. */
    private void buzz(int times) {
        Vibrator v = getSystemService(Vibrator.class);
        if (tone == null) tone = new ToneGenerator(AudioManager.STREAM_ALARM, 100);
        long[] p;
        if (times == 1) {
            p = new long[] {0, 500, 150, 500, 150, 500}; // 시작: 길게 3번 (약 1.8초)
            tone.startTone(ToneGenerator.TONE_CDMA_ALERT_CALL_GUARD, 1500);
        } else {
            p = new long[times * 2];
            for (int i = 0; i < times; i++) { p[i * 2] = i == 0 ? 0 : 200; p[i * 2 + 1] = 200; }
            tone.startTone(ToneGenerator.TONE_PROP_ACK, 600);
        }
        if (v == null) return;
        android.media.AudioAttributes aa = new android.media.AudioAttributes.Builder()
            .setUsage(android.media.AudioAttributes.USAGE_ALARM).build();
        v.vibrate(VibrationEffect.createWaveform(p, -1), aa);
    }

    private void finish() {
        sm.unregisterListener(this);
        try { out.close(); } catch (IOException ignored) { }
        out = null;
        if (tone != null) tone.release();
        Log.i(TAG, "끝");
        if (wakeLock.isHeld()) wakeLock.release();
        thread.quitSafely();
        stopSelf();
    }

    private void write(String line) {
        if (out == null) return;
        try { out.write(line); out.write('\n'); } catch (IOException ignored) { }
    }

    @Override
    public void onSensorChanged(SensorEvent e) {
        int type = e.sensor.getType();
        if (type == Sensor.TYPE_ACCELEROMETER)
            write("A," + e.timestamp + "," + e.values[0] + "," + e.values[1] + "," + e.values[2]);
        else if (type == Sensor.TYPE_LIGHT)
            write("L," + e.timestamp + "," + e.values[0]);
    }

    @Override public void onAccuracyChanged(Sensor s, int a) { }
    @Override public IBinder onBind(Intent i) { return null; }
}
