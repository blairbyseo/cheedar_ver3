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
 * 조도센서·가속도센서를 켜서 값을 SensorEpoch 에 흘려 넣는다. 2026-11-30 추가 — 기록 전용.
 *
 * 수면 서비스가 마이크로 재는 동안에만 켠다(startMic ~ onMicStopped). 그동안은 서비스가 CPU 를 깨워 두므로
 * (PARTIAL_WAKE_LOCK) 화면이 꺼져 있어도 값이 들어온다. 두 센서 모두 권한이 필요 없다.
 * 센서가 없는 폰에서는 아무 일도 하지 않고, 그 항목은 null 로 남는다.
 */
final class SleepSensors implements SensorEventListener {

    private static final String TAG = "SleepSensors";

    private final SensorManager manager;
    private final SensorEpoch epoch = new SensorEpoch();
    private HandlerThread thread;

    SleepSensors(Context context) {
        manager = (SensorManager) context.getSystemService(Context.SENSOR_SERVICE);
    }

    /** 센서를 켠다. 이미 켜져 있으면 그대로. */
    void start() {
        if (manager == null || thread != null) return;
        epoch.reset();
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
    }

    /** 방금 끝난 30초 칸의 값. 녹음 스레드가 부른다. */
    SensorEpoch.Reading take() {
        return epoch.take();
    }

    @Override
    public void onSensorChanged(SensorEvent event) {
        int type = event.sensor.getType();
        if (type == Sensor.TYPE_LIGHT) epoch.onLight(event.values[0]);
        else if (type == Sensor.TYPE_ACCELEROMETER) epoch.onAccel(event.values[0], event.values[1], event.values[2]);
    }

    @Override
    public void onAccuracyChanged(Sensor sensor, int accuracy) {
        // 쓰지 않음
    }
}
