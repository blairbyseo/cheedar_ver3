package com.cheddar.care.sleep;

import android.content.Context;
import android.os.PowerManager;
import android.util.Log;
import java.io.IOException;
import java.io.OutputStream;
import java.net.CookieHandler;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * 앱을 열지 않아도 그 밤 결과를 서버로 보낸다(2026-12-06).
 *
 * 전에는 화면 쪽(src/sleep/sleepSound.js)만 보낼 수 있어서, 사용자가 앱을 열 때까지
 * 결과가 폰에만 남아 있었다. 이제 측정이 끝나는 순간 서비스가 직접 POST /api/health/sleep 한다.
 *
 * - 서버 주소: 화면이 앱을 열 때 알려 준 값(SleepSessionStore.apiBase). 아직 모르면 보내지 않는다.
 * - 로그인: 화면이 쓰는 쿠키 저장소(android.webkit.CookieManager)에서 꺼낸다. 로그인이 풀렸으면(401)
 *   그대로 두고, 다음에 앱을 열 때 화면 쪽이 보낸다.
 * - 보낸 결과는 지우지 않고 '보냄' 표시만 한다 — 화면이 다음에 열릴 때 홈 카드에 보여 주고 지운다.
 * - 결과가 없는 밤은 이유와 30초 기록을 /sleep-empty 로 따로 보낸다(2026-12-16). 원인 확인용.
 * - 실패하면 그대로 남는다. 잠금 해제 때 다시 해 보되(SleepRecordService) 10분에 한 번만.
 */
final class SleepUploader {

    private static final String TAG = "SleepUploader";
    private static final String PATH = "/api/health/sleep";
    private static final String EMPTY_PATH = "/api/health/sleep-empty";
    private static final long RETRY_GAP_MS = 10 * 60_000L;
    private static final int TIMEOUT_MS = 20_000;
    private static final long WAKE_LOCK_MS = 60_000L;
    /** 화면 쪽 전송(sleepSound.js)과 같은 필드만 보낸다. */
    private static final String[] FIELDS = {
        "day", "asleep_minutes", "bed_start", "wake_end",
        "deep_minutes", "light_minutes", "rem_minutes", "awake_minutes", "awakenings",
        "sleep_efficiency", "breathing_rate", "breathing_detected_pct",
        "apnea_count", "hypopnea_count", "sensor_series",
    };

    private static final Object LOCK = new Object();
    private static boolean running;
    private static long lastAttemptMs;

    private SleepUploader() {}

    /** 못 보낸 결과가 있으면 뒤에서 보낸다. force=false 면 직전 시도 후 10분 안에는 다시 하지 않는다. */
    static void uploadAsync(Context context, boolean force) {
        final Context app = context.getApplicationContext();
        final SleepSessionStore store = SleepSessionStore.get(app);
        if (store.apiBase() == null) return;
        if (!hasUnsent(store.pendingNights()) && store.emptyNights().length() == 0) return;
        synchronized (LOCK) {
            long now = System.currentTimeMillis();
            if (running) return;
            if (!force && now - lastAttemptMs < RETRY_GAP_MS) return;
            running = true;
            lastAttemptMs = now;
        }
        new Thread(() -> {
            PowerManager.WakeLock lock = null;
            try {
                PowerManager pm = (PowerManager) app.getSystemService(Context.POWER_SERVICE);
                if (pm != null) {
                    lock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "cheddar:sleep-upload");
                    lock.acquire(WAKE_LOCK_MS);
                }
                try {
                    upload(store);
                } finally {
                    uploadEmpty(store); // 수면 결과 전송이 실패해도 따로 시도한다
                }
            } catch (Exception ex) {
                Log.w(TAG, "수면 결과 전송 실패 — 다음에 다시 보냄: " + ex);
            } finally {
                if (lock != null && lock.isHeld()) lock.release();
                synchronized (LOCK) {
                    running = false;
                }
            }
        }, "cheddar-sleep-upload").start();
    }

    private static boolean hasUnsent(JSONArray pending) {
        for (int i = 0; i < pending.length(); i++) {
            JSONObject o = pending.optJSONObject(i);
            if (o != null && !o.optBoolean(SleepSessionStore.F_SENT, false)) return true;
        }
        return false;
    }

    private static void upload(SleepSessionStore store) throws IOException, JSONException {
        String base = store.apiBase();
        JSONArray pending = store.pendingNights();
        // 같은 날이 두 번 있으면 더 오래 잔 쪽만 — 서버는 날짜당 한 줄(화면 쪽과 같은 규칙)
        Map<String, JSONObject> byDay = new LinkedHashMap<>();
        Set<String> ids = new HashSet<>();
        for (int i = 0; i < pending.length(); i++) {
            JSONObject o = pending.optJSONObject(i);
            if (o == null || o.optBoolean(SleepSessionStore.F_SENT, false)) continue;
            ids.add(o.optString("sessionId"));
            String day = o.optString("day");
            JSONObject prev = byDay.get(day);
            if (prev == null || o.optInt("asleep_minutes") > prev.optInt("asleep_minutes")) byDay.put(day, o);
        }
        if (base == null || byDay.isEmpty()) return;

        JSONArray nights = new JSONArray();
        for (JSONObject o : byDay.values()) {
            JSONObject n = new JSONObject();
            for (String f : FIELDS) {
                if (o.has(f)) n.put(f, o.get(f));
            }
            nights.put(n);
        }
        byte[] body = new JSONObject().put("source", "phone_mic").put("nights", nights)
            .toString().getBytes(StandardCharsets.UTF_8);

        int code = post(base + PATH, body);
        if (code >= 200 && code < 300) {
            store.markSent(ids);
            Log.i(TAG, "수면 결과 " + nights.length() + "밤 전송");
        } else if (code > 0) {
            Log.w(TAG, "수면 결과 전송 실패 " + code + " — 앱을 열 때 다시 보냄");
        }
    }

    /** 결과가 없는 밤을 한 밤씩 보낸다. 실패하면 남겨 두고 다음 기회에 다시 보낸다(30일까지). */
    private static void uploadEmpty(SleepSessionStore store) throws IOException, JSONException {
        JSONArray empty = store.emptyNights();
        for (int i = 0; i < empty.length(); i++) {
            JSONObject night = empty.optJSONObject(i);
            if (night == null) continue;
            String id = night.optString("sessionId");
            night.remove("sessionId");
            String series = store.archivedSeries(id);
            if (series != null) night.put("sensor_series", new JSONObject(series));
            int code = post(store.apiBase() + EMPTY_PATH, night.toString().getBytes(StandardCharsets.UTF_8));
            if (code >= 200 && code < 300) {
                store.removeEmpty(id);
                Log.i(TAG, "결과 없는 밤 전송: " + night.optString("reason"));
            } else {
                Log.w(TAG, "결과 없는 밤 전송 실패 " + code);
                return;
            }
        }
    }

    /** JSON 을 보내고 응답 코드를 돌려준다. 로그인 쿠키가 없어 보내지 않았으면 -1. */
    private static int post(String url, byte[] body) throws IOException {
        // 앱 화면이 떠 있던 프로세스면 Capacitor 가 쿠키를 알아서 붙이고 갱신한다.
        // 서비스만 되살아난 프로세스면 그런 게 없어 직접 붙인다.
        boolean manualCookies = CookieHandler.getDefault() == null;
        android.webkit.CookieManager cookies = android.webkit.CookieManager.getInstance();
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        try {
            conn.setConnectTimeout(TIMEOUT_MS);
            conn.setReadTimeout(TIMEOUT_MS);
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            conn.setFixedLengthStreamingMode(body.length);
            conn.setRequestProperty("Content-Type", "application/json");
            conn.setRequestProperty("X-Client-Platform", "android");
            if (manualCookies) {
                String cookie = cookies.getCookie(url);
                if (cookie == null || cookie.isEmpty()) {
                    Log.i(TAG, "로그인 쿠키 없음 — 앱을 열 때 보냄");
                    return -1;
                }
                conn.setRequestProperty("Cookie", cookie);
            }
            try (OutputStream out = conn.getOutputStream()) {
                out.write(body);
            }
            int code = conn.getResponseCode();
            if (manualCookies) {
                // 서버가 로그인 기간을 늘려 주면(슬라이딩 연장) 그 쿠키를 저장한다
                List<String> set = conn.getHeaderFields().get("Set-Cookie");
                if (set != null) {
                    for (String c : set) cookies.setCookie(url, c);
                    cookies.flush();
                }
            }
            return code;
        } finally {
            conn.disconnect();
        }
    }
}
