package com.cheddar.care.sleep;

/**
 * 엎어 둔 폰을 집는 순간의 밝기를 잰다. 2026-12-06 추가.
 *
 * 엎어 둔 폰의 조도센서는 방이 밝아도 0 이라, 불을 켠 채 폰을 엎어 두고 깨어 있던 시간을 30초 평균 밝기로는
 * 알 수 없다. 대신 폰을 뒤집어 든 직후 3초 동안 가장 밝았던 값을 남긴다(SleepRules — 40 이상이면 불 켠 방).
 * 실험(A15, 2026-12-06): 방 불 64 · 책상 스탠드 83 · 불 끔 0~1. 3초인 이유 — 그 뒤에는 화면 밝기·손 그림자가 섞인다.
 *
 * - 엎어짐: 화면 방향 중력이 −0.9g 이하. 5초 이상 엎어져 있다가 벗어나면 '집음'으로 본다.
 * - 조도센서는 값이 바뀔 때만 알려 주므로, 집는 순간까지의 마지막 값도 후보에 넣는다.
 * 안드로이드 API 를 쓰지 않아 기기 없이 시험할 수 있다. 센서 스레드와 서비스 스레드가 함께 부른다.
 */
final class PickupLight {

    static final float FACE_DOWN_G = -0.9f;
    static final long MIN_DOWN_MS = 5_000L;
    static final long WINDOW_MS = 3_000L;

    private long downSince = -1;
    private long windowStart = -1;
    private float windowMax = Float.NaN;
    private float lastLux = Float.NaN;

    /** 가속도 한 번. 3초 창이 끝났으면 {집은 시각ms, 최대 밝기}, 아니면 null. */
    synchronized long[] onAccel(float z, long nowMs) {
        long[] done = closeIfDue(nowMs);
        if (z / SensorEpoch.GRAVITY <= FACE_DOWN_G) {
            if (downSince < 0) downSince = nowMs;
        } else {
            if (downSince >= 0 && nowMs - downSince >= MIN_DOWN_MS && windowStart < 0) {
                windowStart = nowMs;
                windowMax = lastLux;
            }
            downSince = -1;
        }
        return done;
    }

    /** 밝기 한 번. 3초 창이 끝났으면 {집은 시각ms, 최대 밝기}, 아니면 null. */
    synchronized long[] onLight(float lux, long nowMs) {
        if (Float.isNaN(lux) || lux < 0) return null;
        long[] done = closeIfDue(nowMs);
        lastLux = lux;
        if (windowStart >= 0 && (Float.isNaN(windowMax) || lux > windowMax)) windowMax = lux;
        return done;
    }

    /** 센서를 끌 때 — 열려 있는 창이 있으면 지금까지의 값으로 닫는다. */
    synchronized long[] flush() {
        long[] done = windowStart >= 0 ? close() : null;
        downSince = -1;
        return done;
    }

    synchronized void reset() {
        downSince = -1;
        windowStart = -1;
        windowMax = Float.NaN;
        lastLux = Float.NaN;
    }

    private long[] closeIfDue(long nowMs) {
        return windowStart >= 0 && nowMs - windowStart > WINDOW_MS ? close() : null;
    }

    private long[] close() {
        long at = windowStart;
        float max = windowMax;
        windowStart = -1;
        windowMax = Float.NaN;
        if (Float.isNaN(max)) return null; // 밝기 값을 한 번도 못 받음 — 알 수 없음
        return new long[] { at, Math.min(100_000L, Math.round((double) max)) };
    }
}
