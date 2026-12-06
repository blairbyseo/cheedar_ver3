package com.cheddar.care.sleep;

import java.util.List;
import java.util.Map;

/**
 * 30초 한 칸 동안의 밝기(조도센서)·움직임(가속도센서) 메모장. 2026-11-30 추가.
 *
 * 2026-12-06 부터 수면 판정에 쓴다(SleepRules — 손에 듦·뒤척임·불 켜짐). 그 전 일주일은 기록만 했다.
 * 안드로이드 API 를 쓰지 않아 기기 없이 시험할 수 있다(센서 연결은 SleepSensors).
 *
 * 센서 스레드(onLight/onAccel)와 녹음 스레드(take)가 함께 부르므로 모두 synchronized.
 */
final class SensorEpoch {

    static final float GRAVITY = 9.80665f;
    private static final int MAX_LUX = 100_000;
    private static final int MAX_MOVE = 100_000;

    /** 한 칸의 값. 센서가 없거나 값이 안 들어온 항목은 null. */
    static final class Reading {
        /** 평균 밝기(lux). 폰이 엎어져 있거나 덮여 있으면 방이 밝아도 0 에 가깝다 — face 와 같이 봐야 한다. */
        final Integer lux;
        /** 움직임 크기: 연속한 두 측정값 차이의 RMS, 단위 mm/s². 가만히 둔 폰은 센서 잡음 수준(수십). */
        final Integer move;
        /** 그 칸에서 가장 컸던 한 번의 차이(mm/s²). 뒤척임·집어 들기처럼 짧은 움직임이 여기에 남는다. */
        final Integer peak;
        /** 폰 자세: 화면 방향의 중력 성분 ÷ 중력 × 100. +100 화면이 위, −100 엎어짐, 0 근처는 세워짐. */
        final Integer face;

        Reading(Integer lux, Integer move, Integer peak, Integer face) {
            this.lux = lux;
            this.move = move;
            this.peak = peak;
            this.face = face;
        }

        boolean isEmpty() {
            return lux == null && move == null && peak == null && face == null;
        }

        /** 기록 파일 한 줄: "S,칸끝시각ms,밝기,움직임,최대움직임,자세" — 없는 값은 x. */
        String toLine(long endMs) {
            return "S," + endMs + "," + str(lux) + "," + str(move) + "," + str(peak) + "," + str(face);
        }

        /** 파일 한 줄 → {칸끝시각, 값}. 센서 줄이 아니거나 깨진 줄이면 null. */
        static Map.Entry<Long, Reading> fromLine(String line) {
            if (line == null || !line.startsWith("S,")) return null;
            String[] p = line.trim().split(",");
            if (p.length != 6) return null;
            try {
                return new java.util.AbstractMap.SimpleEntry<>(
                    Long.parseLong(p[1]), new Reading(num(p[2]), num(p[3]), num(p[4]), num(p[5])));
            } catch (NumberFormatException e) {
                return null; // 앱이 쓰다 꺼진 마지막 줄
            }
        }

        private static String str(Integer v) {
            return v == null ? "x" : v.toString();
        }

        private static Integer num(String s) {
            return "x".equals(s) ? null : Integer.valueOf(s);
        }
    }

    // 밝기 — 값이 바뀔 때만 들어오는 센서라, 한 칸 동안 안 들어오면 마지막 값이 그대로인 것
    private double luxSum;
    private int luxCount;
    private float lastLux = Float.NaN;

    // 움직임·자세
    private boolean hasPrev;
    private float px, py, pz;
    private double deltaSqSum;
    private float deltaMax;
    private int deltaCount;
    private double zSum;
    private int zCount;

    synchronized void onLight(float lux) {
        if (Float.isNaN(lux) || lux < 0) return;
        lastLux = lux;
        luxSum += lux;
        luxCount++;
    }

    synchronized void onAccel(float x, float y, float z) {
        if (hasPrev) {
            float dx = x - px, dy = y - py, dz = z - pz;
            float d = (float) Math.sqrt(dx * dx + dy * dy + dz * dz);
            deltaSqSum += (double) d * d;
            if (d > deltaMax) deltaMax = d;
            deltaCount++;
        }
        px = x;
        py = y;
        pz = z;
        hasPrev = true;
        zSum += z;
        zCount++;
    }

    /** 지금까지 모은 한 칸을 꺼내고 다음 칸을 위해 비운다(마지막 밝기·마지막 가속도 값은 이어 쓴다). */
    synchronized Reading take() {
        Integer lux = null;
        if (luxCount > 0) lux = clamp(Math.round(luxSum / luxCount), 0, MAX_LUX);
        else if (!Float.isNaN(lastLux)) lux = clamp(Math.round(lastLux), 0, MAX_LUX);

        Integer move = null, peak = null, face = null;
        if (deltaCount > 0) {
            move = clamp(Math.round(Math.sqrt(deltaSqSum / deltaCount) * 1000.0), 0, MAX_MOVE);
            peak = clamp(Math.round(deltaMax * 1000.0), 0, MAX_MOVE);
        }
        if (zCount > 0) face = clamp(Math.round(zSum / zCount / GRAVITY * 100.0), -100, 100);

        luxSum = 0;
        luxCount = 0;
        deltaSqSum = 0;
        deltaMax = 0;
        deltaCount = 0;
        zSum = 0;
        zCount = 0;
        return new Reading(lux, move, peak, face);
    }

    /** 측정을 새로 시작할 때 — 멈춰 있던 동안의 값이 다음 칸에 섞이지 않게 모두 비운다. */
    synchronized void reset() {
        take();
        lastLux = Float.NaN;
        hasPrev = false;
    }

    private static int clamp(long v, int lo, int hi) {
        return (int) Math.max(lo, Math.min(hi, v));
    }

    // ───────── 하룻밤 묶음 ─────────

    static final int SERIES_VERSION = 2; // 2: 소리 특징(rms·rms_sd·speech·breath_ms·breath_cv) 추가(2026-12-01)
    /** 이보다 칸이 많으면(정상이라면 12시간 = 1,440칸) 묶음을 만들지 않는다 — 서버도 같은 한도. */
    static final int MAX_SERIES_EPOCHS = 2_000;

    /**
     * 하룻밤의 30초 칸과 센서 값을 서버로 보낼 JSON 한 덩어리로 만든다. 소리는 들어 있지 않다.
     *
     * {"v":1,"start_ms":첫 칸 끝시각,"t":[첫 칸부터 몇 초 뒤],"phase":[…],"lux":[…],"move":[…],"peak":[…],"face":[…]}
     * - phase: 그 칸의 소리 판정(다듬기 전) 0 깸 · 1 얕은 잠 · 2 깊은 잠 · 3 렘, −1 은 화면이 켜져 있어 재지 않은 칸
     * - lux·move·peak·face 는 Reading 과 같은 단위, 값이 없으면 null
     * - 소리 특징(판정에 쓰인 숫자 그대로 — 소리 자체가 아니다). 화면이 켜져 있던 칸은 null:
     *     rms 평균 소리 크기 × 1,000,000 · rms_sd 크기의 표준편차 × 1,000,000 · speech 말소리 비율 × 1,000
     *     breath_ms 숨 주기(ms, 안 잡혔으면 null) · breath_cv 숨 간격 변동계수 × 1,000(숨이 안 잡혔으면 null)
     *   마이크 감도가 기종마다 달라 rms 는 기종 사이에 그대로 비교할 수 없다.
     * - pick(선택, 2026-12-06): 엎어 둔 폰을 집은 순간들 [[첫 칸부터 몇 초 뒤, 집은 뒤 3초 최대 밝기], …]. 없으면 키도 없다.
     * 칸이 없거나 너무 많으면 null(묶음 없음). 센서가 없는 폰은 센서 배열이 전부 null 이다.
     */
    static String seriesJson(List<Epoch> epochs, Map<Long, Reading> readings) {
        return seriesJson(epochs, readings, java.util.Collections.emptyList());
    }

    static final int MAX_PICKUPS = 200;

    static String seriesJson(List<Epoch> epochs, Map<Long, Reading> readings, List<long[]> pickups) {
        int n = epochs.size();
        if (n == 0 || n > MAX_SERIES_EPOCHS) return null;
        long start = epochs.get(0).endMs;
        StringBuilder t = new StringBuilder(), phase = new StringBuilder(), lux = new StringBuilder(),
            move = new StringBuilder(), peak = new StringBuilder(), face = new StringBuilder(),
            rms = new StringBuilder(), rmsSd = new StringBuilder(), speech = new StringBuilder(),
            breathMs = new StringBuilder(), breathCv = new StringBuilder();
        for (int i = 0; i < n; i++) {
            Epoch e = epochs.get(i);
            Reading r = readings.get(e.endMs);
            String sep = i == 0 ? "" : ",";
            t.append(sep).append(Math.round((e.endMs - start) / 1000.0));
            phase.append(sep).append(e.isScreenOnFill() ? -1 : e.phase);
            lux.append(sep).append(r == null || r.lux == null ? "null" : r.lux.toString());
            move.append(sep).append(r == null || r.move == null ? "null" : r.move.toString());
            peak.append(sep).append(r == null || r.peak == null ? "null" : r.peak.toString());
            face.append(sep).append(r == null || r.face == null ? "null" : r.face.toString());
            boolean fill = e.isScreenOnFill();
            boolean breath = !fill && e.breathPeriodS > 0f;
            rms.append(sep).append(fill ? "null" : String.valueOf(clamp(Math.round(e.meanRms * 1e6), 0, 1_000_000)));
            rmsSd.append(sep).append(fill ? "null"
                : String.valueOf(clamp(Math.round(Math.sqrt(Math.max(0f, e.rmsVariance)) * 1e6), 0, 1_000_000)));
            speech.append(sep).append(fill ? "null" : String.valueOf(clamp(Math.round(e.externalAudioFraction * 1000.0), 0, 1000)));
            breathMs.append(sep).append(breath ? String.valueOf(clamp(Math.round(e.breathPeriodS * 1000.0), 0, 20_000)) : "null");
            breathCv.append(sep).append(breath ? String.valueOf(clamp(Math.round(e.breathPeriodCv * 1000.0), 0, 10_000)) : "null");
        }
        StringBuilder pick = new StringBuilder();
        int picks = 0;
        for (long[] p : pickups) {
            long sec = Math.round((p[0] - start) / 1000.0);
            if (sec < -60 || sec > 86_400 || picks >= MAX_PICKUPS) continue;
            pick.append(picks++ == 0 ? "" : ",").append('[').append(sec).append(',').append(clamp(p[1], 0, MAX_LUX)).append(']');
        }
        return "{\"v\":" + SERIES_VERSION + ",\"start_ms\":" + start
            + ",\"t\":[" + t + "],\"phase\":[" + phase + "],\"lux\":[" + lux + "],\"move\":[" + move
            + "],\"peak\":[" + peak + "],\"face\":[" + face + "],\"rms\":[" + rms + "],\"rms_sd\":[" + rmsSd
            + "],\"speech\":[" + speech + "],\"breath_ms\":[" + breathMs + "],\"breath_cv\":[" + breathCv + "]"
            + (picks > 0 ? ",\"pick\":[" + pick + "]" : "") + "}";
    }
}
