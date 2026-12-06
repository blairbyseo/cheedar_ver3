package com.cheddar.care.sleep;

import android.content.Context;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Log;

/**
 * 조도센서·가속도센서를 켜서 값을 SensorEpoch 에 흘려 넣는다. 2026-11-30 추가.
 * 2026-12-06 부터 수면 판정에 쓴다(SleepRules). 엎어 둔 폰을 집는 순간의 밝기도 잰다(PickupLight).
 *
 * 수면 서비스가 마이크로 재는 동안에만 켠다(startMic ~ onMicStopped). 그동안은 서비스가 CPU 를 깨워 두므로
 * (PARTIAL_WAKE_LOCK) 화면이 꺼져 있어도 값이 들어온다. 두 센서 모두 권한이 필요 없다.
 * 센서가 없는 폰에서는 아무 일도 하지 않고, 그 항목은 null 로 남는다.
 */
final class SleepSensors implements SensorEventListener {

    private static final String TAG = "SleepSensors";

    private final SensorManager manager;
    private final SensorEpoch epoch = new SensorEpoch();
    private final PickupLight pickup = new PickupLight();
    private final PickupListener pickupListener;
    private HandlerThread thread;

    /** 엎어 둔 폰을 집었을 때 — 집은 시각과 그 뒤 3초 동안의 최대 밝기. 센서 스레드에서 불린다. */
    interface PickupListener {
        void onPickup(long timeMs, int maxLux);
    }

    SleepSensors(Context context, PickupListener pickupListener) {
        this.pickupListener = pickupListener;
        manager = (SensorManager) context.getSystemService(Context.SENSOR_SERVICE);
    }

    /** 센서를 켠다. 이미 켜져 있으면(잠깐 멈췄다 바로 이어 잴 때) 30초 칸 값만 비운다. */
    void start() {
        if (manager == null) return;
        epoch.reset();
        if (thread != null) return;
        pickup.reset();
        thread = new HandlerThread("cheddar-sleep-sensors");
        thread.start();
        Handler handler = new Handler(thread.getLooper());
        Sensor light = manager.getDefaultSensor(Sensor.TYPE_LIGHT);
        Sensor accel = manager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER);
        // SENSOR_DELAY_NORMAL = 약 0.2초마다. 뒤척임·집어 들기를 보기엔 충분하고 배터리 부담이 작다
        boolean lightOn = light != null && manager.registerListener(this, light, SensorManager.SENSOR_DELAY_NORMAL, handler);
        boolean accelOn = accel != null && manager.registerListener(this, accel, SensorManager.SENSOR_DELAY_NORMAL, handler);
        Log.i(TAG, "센서 켬 — 밝기=" + lightOn + " 움직임=" + accelOn);
    }

    void stop() {
        if (thread == null) return;
        if (manager != null) manager.unregisterListener(this);
        thread.quitSafely();
        thread = null;
        emit(pickup.flush());
    }

    /** 방금 끝난 30초 칸의 값. 녹음 스레드가 부른다. */
    SensorEpoch.Reading take() {
        return epoch.take();
    }

    @Override
    public void onSensorChanged(SensorEvent event) {
        int type = event.sensor.getType();
        long now = System.currentTimeMillis();
        if (type == Sensor.TYPE_LIGHT) {
            epoch.onLight(event.values[0]);
            emit(pickup.onLight(event.values[0], now));
        } else if (type == Sensor.TYPE_ACCELEROMETER) {
            epoch.onAccel(event.values[0], event.values[1], event.values[2]);
            emit(pickup.onAccel(event.values[2], now));
        }
    }

    private void emit(long[] p) {
        if (p != null && pickupListener != null) pickupListener.onPickup(p[0], (int) p[1]);
    }

    @Override
    public void onAccuracyChanged(Sensor sensor, int accuracy) {
        // 쓰지 않음
    }
}
