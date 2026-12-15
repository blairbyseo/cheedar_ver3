package com.cheddar.care.sleep;

import java.time.Instant;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.List;

/**
 * '매일 밤 자동 수면 측정'의 시간 규칙. 안드로이드 API 를 쓰지 않아 기기 없이 시험할 수 있다.
 * 사용자가 정하는 값은 없다(2026-11-08 사용자 결정 — 시작 시각 설정 제거).
 *
 * - 시작할 수 있는 시간: 밤 9시 ~ 다음 날 오전 9시. 이 안에서 처음 화면이 꺼졌을 때 그 밤 측정을 시작한다.
 *   같은 밤에 이미 끝난 측정이 있으면 다시 시작하지 않는다.
 * - 재는 동안: '휴대폰 화면이 꺼져 있을 때만' 마이크를 켠다. 화면이 켜지면(폰을 쓰는 중 = 깨어 있음)
 *   잠시 멈추고, 그 시간은 '깸'으로 채운다.
 * - 측정 끝: 오전 11시(2026-12-07 사용자 결정 — 12-06 하루는 낮 12시, 그 전엔 아침 첫 잠금 해제 또는 오전 9시).
 *   아침에 폰을 잠깐 보고 다시 자는 잠·늦잠을 놓치지 않으려고 잠금을 풀어도 끝내지 않는다.
 *   녹음 중이면 11시 정각에, 아니면 11시가 지난 뒤의 첫 화면 변화에 끝난다.
 * - 아침 잠금 해제(오전 5시 이후·3시간 넘게 잰 뒤): 측정은 계속하되, 그때까지의 기록으로 결과를 먼저 만들어
 *   보낸다(isMorningUnlock). 11시에 나오는 최종 결과가 그것을 바꾼다.
 */
public final class SleepAuto {

    static final int NIGHT_START_MINUTE = 21 * 60;              // 밤 9시(2026-11-25 사용자 결정, 전엔 8시)
    static final long NIGHT_LENGTH_MS = 12L * 60 * 60 * 1000;    // 시작할 수 있는 시간: ~ 다음 날 오전 9시
    static final long MIN_RECORD_MS = 3L * 60 * 60 * 1000;       // 이보다 짧게 쟀으면 아침 잠금 해제에도 결과를 미리 만들지 않음
    static final int WAKE_FROM_HOUR = 5;
    static final int HARD_END_HOUR = 11;                         // 2026-12-07 사용자 결정(12-06 은 낮 12시, 11-25~12-06 은 오전 9시)
    static final long EPOCH_MS = 30_000L;
    static final int MIN_AWAKE_FILL = 3;                         // 5칸 다듬기에도 '깸'이 남도록 최소 3칸
    static final int MAX_AWAKE_FILL = 16 * 120;                  // 안전장치: 16시간

    private SleepAuto() {}

    /** now 직전(또는 같은)의 밤 시작(밤 9시). */
    static long nightStartMs(long nowMs, ZoneId zone) {
        ZonedDateTime now = Instant.ofEpochMilli(nowMs).atZone(zone);
        ZonedDateTime today = now.toLocalDate().atStartOfDay(zone).plusMinutes(NIGHT_START_MINUTE);
        return (today.toInstant().toEpochMilli() <= nowMs ? today : today.minusDays(1)).toInstant().toEpochMilli();
    }

    /** 다음 밤 시작. */
    static long nextNightStartMs(long nowMs, ZoneId zone) {
        long last = nightStartMs(nowMs, zone);
        return Instant.ofEpochMilli(last).atZone(zone).plusDays(1).toInstant().toEpochMilli();
    }

    /** 지금이 새 측정을 시작할 수 있는 시간(밤 9시 ~ 오전 9시)인지. */
    static boolean inNight(long nowMs, ZoneId zone) {
        return nowMs - nightStartMs(nowMs, zone) < NIGHT_LENGTH_MS;
    }

    /** 화면이 꺼진 지금 새 측정을 시작할지 — 밤 구간이고, 이번 밤에 끝난 측정이 아직 없을 때. */
    static boolean shouldStartSession(long nowMs, long lastFinishedMs, ZoneId zone) {
        return inNight(nowMs, zone) && lastFinishedMs < nightStartMs(nowMs, zone);
    }

    /**
     * 수면 서비스 없이 '측정 중'으로 남은 기록(앱 업데이트·시스템 종료로 앱이 다시 뜬 경우)을 끊김으로
     * 마감할지. 자동 기록이 켜져 있고 그 밤(오전 11시 전)이 안 끝났으면 마감하지 않는다 — 서비스가 다시 떠서
     * 이어 잰다. 2026-11-24 실기기: 저녁 8시 15분 앱 업데이트로 5분짜리 기록이 마감돼 그날 밤이 통째로 빠졌다.
     */
    static boolean shouldFinishStale(long sessionStartMs, long nowMs, boolean autoEnabled, ZoneId zone) {
        return !autoEnabled || pastHardEnd(sessionStartMs, nowMs, zone);
    }

    /** 측정 시작 후 처음 오는 오전 11시 — 이때 끝낸다. */
    static long hardEndMs(long sessionStartMs, ZoneId zone) {
        ZonedDateTime start = Instant.ofEpochMilli(sessionStartMs).atZone(zone);
        ZonedDateTime noon = start.toLocalDate().atStartOfDay(zone).plusHours(HARD_END_HOUR);
        if (!noon.toInstant().isAfter(start.toInstant())) noon = noon.plusDays(1);
        return noon.toInstant().toEpochMilli();
    }

    static boolean pastHardEnd(long sessionStartMs, long nowMs, ZoneId zone) {
        return nowMs >= hardEndMs(sessionStartMs, zone);
    }

    /** 잠금 해제 순간에 측정을 끝낼지 — 오전 11시가 지났을 때만. 아침에 잠금을 풀어도 끝내지 않는다. */
    static boolean shouldEndOnUnlock(long sessionStartMs, long nowMs, ZoneId zone) {
        return pastHardEnd(sessionStartMs, nowMs, zone);
    }

    /** 아침 잠금 해제인지(오전 5시 이후·3시간 넘게 잰 뒤·11시 전) — 측정은 계속하고 결과만 미리 만든다. */
    static boolean isMorningUnlock(long sessionStartMs, long nowMs, ZoneId zone) {
        if (pastHardEnd(sessionStartMs, nowMs, zone)) return false;
        if (nowMs - sessionStartMs < MIN_RECORD_MS) return false;
        int hour = Instant.ofEpochMilli(nowMs).atZone(zone).getHour();
        return hour >= WAKE_FROM_HOUR && hour < HARD_END_HOUR;
    }

    /**
     * 화면이 켜져 마이크를 멈췄던 구간을 '깸' 칸으로 채운다. 칸이 없으면 앞뒤 잠이 이어져 보여
     * 잠든 시각(5분 연속 잠)이 잘못 잡히기 때문. 짧게 켰어도 최소 3칸(5칸 중앙값 다듬기에 지워지지 않게).
     */
    static List<Epoch> awakeFill(long pausedAtMs, long resumedAtMs) {
        List<Epoch> out = new ArrayList<>();
        long gap = Math.max(0, resumedAtMs - pausedAtMs);
        int n = (int) Math.max(MIN_AWAKE_FILL, Math.min(MAX_AWAKE_FILL, Math.round(gap / (double) EPOCH_MS)));
        long step = Math.max(1, gap / n);
        for (int i = 1; i <= n; i++) {
            out.add(new Epoch(pausedAtMs + step * i, Epoch.AWAKE, 0f, 0f, 0f));
        }
        return out;
    }
}
