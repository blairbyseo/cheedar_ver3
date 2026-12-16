package com.cheddar.care.sleep;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Log;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.FileReader;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * 측정 기록 보관함. 녹음 서비스와 요청 창구(플러그인)가 함께 쓴다.
 *
 * - 진행 상태: SharedPreferences "cheddar_sleep" (측정 중인 세션 id·시작 시각·칸 수)
 * - 30초 판정 기록: filesDir/sleep/&lt;sessionId&gt;.log — 한 줄씩 덧붙이고 매번 닫는다.
 *   앱이 갑자기 꺼져도 그때까지의 기록은 남는다. 소리는 들어 있지 않다.
 *   무호흡·저호흡 의심 사건도 같은 파일에 "E,가운데시각ms,종류,길이ms" 줄로 덧붙인다(2026-11-27).
 *   밝기·움직임 센서 값도 같은 파일에 "S,칸끝시각ms,…" 줄로 덧붙인다(2026-11-30, SensorEpoch).
 *   엎어 둔 폰을 집은 순간의 밝기는 "P,집은시각ms,3초최대밝기" 줄(2026-12-06, PickupLight).
 * - 측정이 끝나면 바로 요약(NightSummary)을 만들어 '보낼 결과' 목록에 넣는다. 기록 파일은
 *   noBackupFilesDir/sleep(구글 백업 제외)으로 옮겨 30일만 두고 지운다(2026-12-16).
 * - 결과가 없는 밤은 이유를 '결과 없는 밤' 목록에 넣고, 보낼 때 기록 파일에서 30초 값을 꺼내 함께 보낸다.
 *   서버에 보내고 나면 markUploaded 로 목록에서 뺀다.
 *
 * 모든 메서드는 synchronized — 녹음 스레드와 플러그인 스레드가 동시에 부를 수 있다.
 */
public final class SleepSessionStore {

    private static final String TAG = "SleepSessionStore";
    private static final String PREFS = "cheddar_sleep";
    private static final String K_SESSION = "session_id";
    private static final String K_STARTED = "started_at";
    private static final String K_EPOCHS = "epoch_count";
    private static final String K_PENDING = "pending";
    private static final int MAX_PENDING = 14;
    /** 결과가 없는 밤 목록(이유만). 화면이 쓰는 K_PENDING 과 섞지 않는다 — 화면은 수면 결과로 알고 보낸다. */
    private static final String K_EMPTY = "empty_nights";
    /** 끊겨서 하룻밤에 여러 번 나뉠 수 있어 30일치보다 넉넉히 둔다. */
    private static final int MAX_EMPTY = 60;
    /** 서버가 최근 31일 안의 밤만 받으므로(_MAX_BACKFILL_DAYS) 그보다 오래 둬도 보낼 수 없다. */
    private static final long KEEP_LOG_MS = 30L * 24 * 60 * 60_000;
    private static final String K_API_BASE = "api_base";
    /** 아침 잠금 해제 때 먼저 보낸 결과의 표시("세션|잔 분|일어난 시각") — 같은 결과를 또 보내지 않으려고. */
    private static final String K_PROVISIONAL = "provisional_mark";
    /** '보낼 결과' 한 줄에 붙는 표시 — 서비스가 이미 서버로 보냈다(SleepUploader). 화면이 확인하면 지운다. */
    static final String F_SENT = "sent";

    /** 측정이 끝났을 때(정상·끊김 모두) 알림. result 는 5분 연속 잠이 없으면 null. */
    public interface FinishListener {
        void onFinished(NightSummary.Result result, boolean normal);
    }

    private static SleepSessionStore instance;

    public static synchronized SleepSessionStore get(Context context) {
        if (instance == null) instance = new SleepSessionStore(context.getApplicationContext());
        return instance;
    }

    private final Context context;
    private final SharedPreferences prefs;
    private volatile FinishListener listener;

    private SleepSessionStore(Context context) {
        this.context = context;
        this.prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    public void setFinishListener(FinishListener l) {
        this.listener = l;
    }

    // ───────── 진행 상태 ─────────

    public synchronized boolean isActive() {
        return prefs.getString(K_SESSION, null) != null;
    }

    public synchronized String sessionId() {
        return prefs.getString(K_SESSION, null);
    }

    public synchronized long startedAt() {
        return prefs.getLong(K_STARTED, 0L);
    }

    public synchronized int epochCount() {
        return prefs.getInt(K_EPOCHS, 0);
    }

    /** 새 측정 시작. 이미 측정 중이면 그 세션 id 를 그대로 돌려준다. */
    public synchronized String beginSession(long nowMs) {
        String current = prefs.getString(K_SESSION, null);
        if (current != null) return current;
        String id = "s" + nowMs;
        File dir = dir();
        if (!dir.exists() && !dir.mkdirs()) Log.w(TAG, "sleep 폴더 생성 실패");
        prefs.edit().putString(K_SESSION, id).putLong(K_STARTED, nowMs).putInt(K_EPOCHS, 0).commit();
        return id;
    }

    /** 30초 판정 한 줄 저장. */
    public synchronized void appendEpoch(Epoch e) {
        String id = prefs.getString(K_SESSION, null);
        if (id == null) return;
        // 시작 버튼보다 먼저 시작된 30초 칸은 버린다 — 이전 측정의 녹음이 이어지던 중에 새 측정이
        // 시작된 경우 등(2026-11-08 실기기에서 첫 칸이 시작 20초 전으로 잡힌 문제)
        long epochStart = e.endMs - NightSummary.EPOCH_SECONDS * 1000L;
        if (epochStart < prefs.getLong(K_STARTED, 0L) - 1000L) {
            Log.w(TAG, "측정 시작 전부터 쌓인 칸이라 버림");
            return;
        }
        try (FileOutputStream out = new FileOutputStream(logFile(id), true)) {
            out.write((e.toLine() + "\n").getBytes(StandardCharsets.UTF_8));
        } catch (IOException ex) {
            Log.e(TAG, "기록 저장 실패", ex);
            return;
        }
        prefs.edit().putInt(K_EPOCHS, prefs.getInt(K_EPOCHS, 0) + 1).apply();
    }

    /** 무호흡(0)·저호흡(1) 의심 사건 한 줄 저장. 측정 중이 아니거나 시작 전 사건이면 버린다. */
    public synchronized void appendEvent(long midMs, int type, long durationMs) {
        String id = prefs.getString(K_SESSION, null);
        if (id == null || midMs < prefs.getLong(K_STARTED, 0L)) return;
        try (FileOutputStream out = new FileOutputStream(logFile(id), true)) {
            out.write(("E," + midMs + "," + type + "," + durationMs + "\n").getBytes(StandardCharsets.UTF_8));
        } catch (IOException ex) {
            Log.e(TAG, "사건 저장 실패", ex);
        }
    }

    /** 30초 칸의 밝기·움직임 센서 값 한 줄 저장. 값이 하나도 없으면 적지 않는다. */
    synchronized void appendSensor(long epochEndMs, SensorEpoch.Reading reading) {
        String id = prefs.getString(K_SESSION, null);
        if (id == null || reading == null || reading.isEmpty()) return;
        try (FileOutputStream out = new FileOutputStream(logFile(id), true)) {
            out.write((reading.toLine(epochEndMs) + "\n").getBytes(StandardCharsets.UTF_8));
        } catch (IOException ex) {
            Log.e(TAG, "센서 값 저장 실패", ex);
        }
    }

    /** 엎어 둔 폰을 집은 순간 한 줄 저장 — 집은 시각과 그 뒤 3초 동안의 최대 밝기. */
    synchronized void appendPickup(long timeMs, int maxLux) {
        String id = prefs.getString(K_SESSION, null);
        if (id == null || timeMs < prefs.getLong(K_STARTED, 0L)) return;
        try (FileOutputStream out = new FileOutputStream(logFile(id), true)) {
            out.write(("P," + timeMs + "," + maxLux + "\n").getBytes(StandardCharsets.UTF_8));
        } catch (IOException ex) {
            Log.e(TAG, "집은 순간 저장 실패", ex);
        }
    }

    /** 기록 파일로 그 밤 결과를 만들어 '보낼 결과'에 넣는다(같은 측정의 앞선 결과는 바꾼다). 잠이 없으면 null. */
    private NightSummary.Result summarize(String id, boolean interrupted) {
        File log = logFile(id);
        List<Epoch> epochs = readEpochs(log);
        Map<Long, SensorEpoch.Reading> sensors = readSensors(log);
        List<long[]> pickups = readPickups(log);
        NightSummary.Result result = NightSummary.compute(id, epochs, readEvents(log), sensors, pickups, interrupted, ZoneId.systemDefault());
        if (result != null) addPending(result, SensorEpoch.seriesJson(epochs, sensors, pickups));
        return result;
    }

    /**
     * 아침 잠금 해제 때: 측정은 오전 11시까지 계속하되, 지금까지의 기록으로 결과를 먼저 만들어 보낸다.
     * 앞서 만든 결과와 잔 시간·일어난 시각이 같으면 아무것도 하지 않는다(아침에 잠금을 풀 때마다 불린다).
     */
    void publishProvisional() {
        synchronized (this) {
            String id = prefs.getString(K_SESSION, null);
            if (id == null) return;
            List<Epoch> epochs = readEpochs(logFile(id));
            NightSummary.Result r = NightSummary.compute(id, epochs, readEvents(logFile(id)), readSensors(logFile(id)),
                readPickups(logFile(id)), false, ZoneId.systemDefault());
            if (r == null) return;
            String mark = id + "|" + r.asleepMinutes + "|" + r.wakeEndMs;
            if (mark.equals(prefs.getString(K_PROVISIONAL, null))) return;
            summarize(id, false);
            prefs.edit().putString(K_PROVISIONAL, mark).commit();
            Log.i(TAG, "아침 잠금 해제 — 지금까지의 결과 " + r.asleepMinutes + "분을 먼저 보냄");
        }
        SleepUploader.uploadAsync(context, true);
    }

    /**
     * 측정 끝. 기록으로 요약을 만들어 '보낼 결과'에 넣고, 기록 파일을 지우고, 진행 상태를 비운다.
     * normal=false 는 멈춤 버튼 없이 끝난 경우(시스템 종료·마이크 문제).
     */
    public NightSummary.Result finishSession(boolean normal) {
        NightSummary.Result result;
        synchronized (this) {
            String id = prefs.getString(K_SESSION, null);
            if (id == null) return null;
            File log = logFile(id);
            result = summarize(id, !normal);
            // 최종 결과가 '잠 없음'이면 아침에 먼저 보낸 결과가 있어도 그대로 남는다
            String provisional = prefs.getString(K_PROVISIONAL, null);
            if (result == null && (provisional == null || !provisional.startsWith(id + "|"))) addEmpty(id, log, !normal);
            archiveLog(id, log);
            pruneOld();
            SharedPreferences.Editor ed = prefs.edit().remove(K_SESSION).remove(K_STARTED).remove(K_EPOCHS).remove(K_PROVISIONAL);
            // 끊김(마이크 문제·앱 종료)으로 끝난 건 '그 밤 끝'이 아니다 — 같은 밤에 다시 잴 수 있게 둔다
            if (normal) ed.putLong(K_LAST_FINISHED, System.currentTimeMillis());
            ed.commit();
        }
        FinishListener l = listener;
        if (l != null) l.onFinished(result, normal);
        // 앱을 열지 않아도 서버로 보낸다. 실패하면 남겨 두고 다음 기회(잠금 해제·앱 열기)에 보낸다
        SleepUploader.uploadAsync(context, true);
        return result;
    }

    // ───────── 매일 밤 자동 측정 설정 ─────────

    private static final String K_AUTO = "auto_enabled";
    private static final String K_AUTO_START = "auto_start_minute";
    private static final String K_LAST_FINISHED = "last_finished_at";

    /** 마지막으로 측정이 정상으로 끝난 시각(아침 자동 종료·'오늘 측정 끝내기'). 같은 밤에 다시 자동 시작하지 않는 데 쓴다. */
    public synchronized long lastFinishedAt() {
        return prefs.getLong(K_LAST_FINISHED, 0L);
    }

    public synchronized boolean isAutoEnabled() {
        return prefs.getBoolean(K_AUTO, false);
    }

    /** 자동 기록 켜기/끄기. 시작 시각은 사용자가 정하지 않는다(SleepAuto 의 밤 구간 고정). */
    public synchronized void setAuto(boolean enabled, int unusedStartMinute) {
        prefs.edit().putBoolean(K_AUTO, enabled).remove(K_AUTO_START).commit();
    }

    /**
     * 측정 중으로 적혀 있는데 수면 서비스가 없으면(밤중에 앱이 꺼짐) 끊김으로 마무리한다.
     * 서비스가 살아 있으면 화면이 켜져 잠시 멈춘 것일 수 있어 건드리지 않는다.
     */
    public void recoverIfStale() {
        pruneOld();
        if (!isActive() || SleepRecordService.isRunning()) return;
        long now = System.currentTimeMillis();
        if (now - startedAt() <= 15_000) return;
        // 그 밤이 아직 안 끝났으면 남겨 둔다 — 서비스가 다시 뜰 때(arm) 이어서 잰다
        if (!SleepAuto.shouldFinishStale(startedAt(), now, isAutoEnabled(), ZoneId.systemDefault())) return;
        Log.i(TAG, "녹음 서비스 없이 남은 측정 → 끊김으로 마무리");
        finishSession(false);
    }

    // ───────── 보낼 결과 ─────────

    public synchronized JSONArray pendingNights() {
        try {
            return new JSONArray(prefs.getString(K_PENDING, "[]"));
        } catch (JSONException e) {
            return new JSONArray();
        }
    }

    public synchronized void markUploaded(Set<String> sessionIds) {
        JSONArray kept = new JSONArray();
        JSONArray all = pendingNights();
        for (int i = 0; i < all.length(); i++) {
            JSONObject o = all.optJSONObject(i);
            if (o != null && !sessionIds.contains(o.optString("sessionId"))) kept.put(o);
        }
        prefs.edit().putString(K_PENDING, kept.toString()).commit();
    }

    /** 서비스가 서버로 보낸 결과에 '보냄' 표시. 목록에는 남겨 둔다 — 화면이 홈 카드에 쓰고 나서 지운다. */
    synchronized void markSent(Set<String> sessionIds) {
        JSONArray all = pendingNights();
        for (int i = 0; i < all.length(); i++) {
            JSONObject o = all.optJSONObject(i);
            if (o == null || !sessionIds.contains(o.optString("sessionId"))) continue;
            try {
                o.put(F_SENT, true);
            } catch (JSONException ignored) {
                // boolean 이라 나지 않는다
            }
        }
        prefs.edit().putString(K_PENDING, all.toString()).commit();
    }

    /** 서버 주소(예: https://api.cheddar-care.com). 화면이 앱을 열 때 알려 준다. 모르면 null. */
    public synchronized String apiBase() {
        return prefs.getString(K_API_BASE, null);
    }

    public synchronized void setApiBase(String base) {
        if (base == null || !(base.startsWith("https://") || base.startsWith("http://"))) return;
        while (base.endsWith("/")) base = base.substring(0, base.length() - 1);
        if (!base.equals(prefs.getString(K_API_BASE, null))) prefs.edit().putString(K_API_BASE, base).apply();
    }

    public static JSONObject toJson(NightSummary.Result r) {
        JSONObject o = new JSONObject();
        try {
            o.put("sessionId", r.sessionId);
            o.put("day", r.day);
            o.put("asleep_minutes", r.asleepMinutes);
            o.put("bed_start", r.bedStartIso());
            o.put("wake_end", r.wakeEndIso());
            o.put("interrupted", r.interrupted);
            o.put("epochs", r.epochCount);
            // 2026-11-27 추가 지표 (DeltaSleep 기반, 검증 안 된 추정값)
            o.put("deep_minutes", r.deepMinutes);
            o.put("light_minutes", r.lightMinutes);
            o.put("rem_minutes", r.remMinutes);
            o.put("awake_minutes", r.awakeMinutes);
            o.put("awakenings", r.awakenings);
            o.put("sleep_efficiency", r.sleepEfficiency);
            o.put("breathing_rate", r.breathingRate == null ? JSONObject.NULL : (double) r.breathingRate);
            o.put("breathing_detected_pct", r.breathingDetectedPct);
            o.put("apnea_count", r.apneaCount);
            o.put("hypopnea_count", r.hypopneaCount);
        } catch (JSONException ignored) {
            // put 에 넣는 값이 모두 문자열·숫자라 실제로는 나지 않는다
        }
        return o;
    }

    /** sensorSeries: 그 밤의 30초 칸별 밝기·움직임 묶음(SensorEpoch.seriesJson). 없으면 null. */
    private void addPending(NightSummary.Result r, String sensorSeries) {
        JSONArray all = new JSONArray();
        JSONArray old = pendingNights();
        for (int i = 0; i < old.length(); i++) {
            JSONObject o = old.optJSONObject(i);
            // 같은 측정의 앞선 결과(아침에 먼저 만든 것)는 새 결과로 바꾼다 — '보냄' 표시도 없어져 다시 보낸다
            if (o != null && !r.sessionId.equals(o.optString("sessionId"))) all.put(o);
        }
        JSONObject night = toJson(r);
        if (sensorSeries != null) {
            try {
                night.put("sensor_series", new JSONObject(sensorSeries));
            } catch (JSONException ex) {
                Log.w(TAG, "센서 묶음을 넣지 못함", ex); // 수면 결과는 그대로 보낸다
            }
        }
        all.put(night);
        // 오래 못 보낸 결과가 끝없이 쌓이지 않게 최근 것만 남긴다
        while (all.length() > MAX_PENDING) all.remove(0);
        prefs.edit().putString(K_PENDING, all.toString()).commit();
    }

    // ───────── 결과가 없는 밤 ─────────

    private void addEmpty(String id, File log, boolean interrupted) {
        long started = prefs.getLong(K_STARTED, 0L);
        long now = System.currentTimeMillis();
        List<Epoch> epochs = readEpochs(log);
        List<ExitLog.Exit> exits = ExitLog.between(context, started, now);
        // 마지막 칸 뒤에 앱이 꺼졌으면 그때부터 측정 종료 시각까지도 못 잰 시간이다
        long last = epochs.isEmpty() ? started : epochs.get(epochs.size() - 1).endMs;
        // (측정 종료 시각이 지나 낮에 꺼진 건 그 밤과 상관없다)
        long nightEnd = Math.min(now, SleepAuto.hardEndMs(started, ZoneId.systemDefault()));
        long stoppedUntil = ExitLog.nearest(exits, last, nightEnd) == null ? 0L : nightEnd;
        NightSummary.Empty e = NightSummary.explainEmpty(epochs, readSensors(log), readPickups(log), stoppedUntil, ZoneId.systemDefault());
        ExitLog.Exit exit = e.gapStartMs > 0
            ? ExitLog.nearest(exits, e.gapStartMs, e.gapStartMs + e.gapMinutes * 60_000L)
            : ExitLog.nearest(exits, started, nightEnd);
        JSONArray all = emptyNights();
        try {
            all.put(new JSONObject()
                .put("sessionId", id)
                .put("day", NightSummary.nightDay(started, ZoneId.systemDefault()))
                .put("started_at", Instant.ofEpochMilli(started).toString())
                .put("ended_at", Instant.now().toString())
                .put("reason", e.reason)
                .put("measured_minutes", e.measuredMinutes)
                .put("candidate_minutes", e.candidateMinutes)
                .put("gap_minutes", e.gapMinutes)
                .put("exit_reason", exit == null ? JSONObject.NULL : exit.reason)
                .put("exit_at", exit == null ? JSONObject.NULL : Instant.ofEpochMilli(exit.atMs).toString())
                .put("interrupted", interrupted));
        } catch (JSONException ex) {
            Log.w(TAG, "결과 없는 밤 기록 실패", ex);
            return;
        }
        while (all.length() > MAX_EMPTY) all.remove(0);
        prefs.edit().putString(K_EMPTY, all.toString()).commit();
        Log.i(TAG, "수면 결과 없음: " + e.reason + " (잰 시간 " + e.measuredMinutes + "분, 잠 후보 " + e.candidateMinutes
            + "분, 꺼져 있던 시간 " + e.gapMinutes + "분, 앱 종료 " + (exit == null ? "기록 없음" : exit.reason) + ")");
    }

    /** 아직 서버에 못 보낸 '결과 없는 밤'. */
    synchronized JSONArray emptyNights() {
        try {
            return new JSONArray(prefs.getString(K_EMPTY, "[]"));
        } catch (JSONException e) {
            return new JSONArray();
        }
    }

    synchronized void removeEmpty(String sessionId) {
        JSONArray kept = new JSONArray();
        JSONArray all = emptyNights();
        for (int i = 0; i < all.length(); i++) {
            JSONObject o = all.optJSONObject(i);
            if (o != null && !sessionId.equals(o.optString("sessionId"))) kept.put(o);
        }
        prefs.edit().putString(K_EMPTY, kept.toString()).commit();
    }

    /** 끝난 측정의 30초 기록 묶음. 파일이 없거나 비었으면 null. */
    synchronized String archivedSeries(String sessionId) {
        File log = new File(archiveDir(), sessionId + ".log");
        return SensorEpoch.seriesJson(readEpochs(log), readSensors(log), readPickups(log));
    }

    private File archiveDir() {
        return new File(context.getNoBackupFilesDir(), "sleep");
    }

    private void archiveLog(String id, File log) {
        if (!log.exists()) return;
        File dir = archiveDir();
        boolean moved = (dir.exists() || dir.mkdirs()) && log.renameTo(new File(dir, id + ".log"));
        if (!moved && !log.delete()) Log.w(TAG, "기록 파일 정리 실패: " + log);
    }

    /** 30일이 지난 기록 파일과 '결과 없는 밤'을 지운다. 측정 시작 시각은 세션 id("s"+시각)에 들어 있다. */
    private synchronized void pruneOld() {
        long oldest = System.currentTimeMillis() - KEEP_LOG_MS;
        File[] files = archiveDir().listFiles();
        if (files != null) {
            for (File f : files) {
                if (f.lastModified() < oldest && !f.delete()) Log.w(TAG, "오래된 기록 삭제 실패: " + f);
            }
        }
        JSONArray all = emptyNights();
        for (int i = 0; i < all.length(); i++) {
            JSONObject o = all.optJSONObject(i);
            String id = o == null ? "" : o.optString("sessionId");
            try {
                if (Long.parseLong(id.substring(1)) < oldest) removeEmpty(id);
            } catch (NumberFormatException | IndexOutOfBoundsException ex) {
                removeEmpty(id);
            }
        }
    }

    // ───────── 파일 ─────────

    private File dir() {
        return new File(context.getFilesDir(), "sleep");
    }

    private File logFile(String sessionId) {
        return new File(dir(), sessionId + ".log");
    }

    /** 사건 줄("E,가운데시각ms,종류,길이ms") → {가운데시각ms, 종류}. */
    private static List<long[]> readEvents(File log) {
        List<long[]> out = new ArrayList<>();
        if (!log.exists()) return out;
        try (BufferedReader r = new BufferedReader(new FileReader(log))) {
            String line;
            while ((line = r.readLine()) != null) {
                if (!line.startsWith("E,")) continue;
                String[] p = line.trim().split(",");
                if (p.length != 4) continue;
                try {
                    out.add(new long[] {Long.parseLong(p[1]), Integer.parseInt(p[2])});
                } catch (NumberFormatException ignored) {
                    // 앱이 쓰다 꺼진 마지막 줄
                }
            }
        } catch (IOException ex) {
            Log.e(TAG, "사건 읽기 실패", ex);
        }
        return out;
    }

    /** 집은 순간 줄("P,집은시각ms,최대밝기") → {집은시각ms, 최대밝기}. */
    private static List<long[]> readPickups(File log) {
        List<long[]> out = new ArrayList<>();
        if (!log.exists()) return out;
        try (BufferedReader r = new BufferedReader(new FileReader(log))) {
            String line;
            while ((line = r.readLine()) != null) {
                if (!line.startsWith("P,")) continue;
                String[] p = line.trim().split(",");
                if (p.length != 3) continue;
                try {
                    out.add(new long[] {Long.parseLong(p[1]), Long.parseLong(p[2])});
                } catch (NumberFormatException ignored) {
                    // 앱이 쓰다 꺼진 마지막 줄
                }
            }
        } catch (IOException ex) {
            Log.e(TAG, "집은 순간 읽기 실패", ex);
        }
        return out;
    }

    /** 센서 줄("S,칸끝시각ms,…") → 칸끝시각별 값. */
    private static Map<Long, SensorEpoch.Reading> readSensors(File log) {
        Map<Long, SensorEpoch.Reading> out = new HashMap<>();
        if (!log.exists()) return out;
        try (BufferedReader r = new BufferedReader(new FileReader(log))) {
            String line;
            while ((line = r.readLine()) != null) {
                Map.Entry<Long, SensorEpoch.Reading> e = SensorEpoch.Reading.fromLine(line);
                if (e != null) out.put(e.getKey(), e.getValue());
            }
        } catch (IOException ex) {
            Log.e(TAG, "센서 값 읽기 실패", ex);
        }
        return out;
    }

    private static List<Epoch> readEpochs(File log) {
        List<Epoch> out = new ArrayList<>();
        if (!log.exists()) return out;
        try (BufferedReader r = new BufferedReader(new FileReader(log))) {
            String line;
            while ((line = r.readLine()) != null) {
                Epoch e = Epoch.fromLine(line);
                if (e != null) out.add(e);
            }
        } catch (IOException ex) {
            Log.e(TAG, "기록 읽기 실패", ex);
        }
        return out;
    }
}
