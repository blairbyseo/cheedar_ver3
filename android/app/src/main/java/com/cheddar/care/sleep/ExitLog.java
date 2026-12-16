package com.cheddar.care.sleep;

import android.app.ActivityManager;
import android.app.ApplicationExitInfo;
import android.content.Context;
import android.os.Build;
import android.util.Log;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * 안드로이드가 남겨 둔 '이 앱이 언제 왜 꺼졌는지'(Android 11+). 결과가 없는 밤의 원인 확인에만 쓴다(2026-12-16).
 * 재부팅은 여기에 안 남을 수 있다.
 */
final class ExitLog {

    private static final int MAX_RECORDS = 16;
    private static final int MAX_REASON_CHARS = 120;
    /** 앱이 꺼지면 쓰다 만 칸(30초)이 사라지므로, 마지막 칸보다 조금 앞선 종료까지 같은 일로 본다. */
    static final long SLACK_MS = 60_000L;

    static final class Exit {
        final long atMs;
        final String reason;

        Exit(long atMs, String reason) {
            this.atMs = atMs;
            this.reason = reason;
        }
    }

    private ExitLog() {}

    static List<Exit> between(Context context, long fromMs, long toMs) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return Collections.emptyList();
        List<Exit> out = new ArrayList<>();
        try {
            ActivityManager am = (ActivityManager) context.getSystemService(Context.ACTIVITY_SERVICE);
            if (am == null) return out;
            for (ApplicationExitInfo x : am.getHistoricalProcessExitReasons(null, 0, MAX_RECORDS)) {
                // 웹뷰 같은 딸린 프로세스가 꺼진 건 측정과 상관없다
                if (!context.getPackageName().equals(x.getProcessName())) continue;
                if (x.getTimestamp() < fromMs || x.getTimestamp() > toMs) continue;
                String detail = x.getDescription();
                String reason = name(x.getReason()) + (detail == null || detail.isEmpty() ? "" : ": " + detail);
                out.add(new Exit(x.getTimestamp(), reason.substring(0, Math.min(reason.length(), MAX_REASON_CHARS))));
            }
        } catch (RuntimeException ex) {
            Log.w("SleepExitLog", "앱 종료 기록을 못 읽음", ex);
        }
        return out;
    }

    /** gapStartMs(측정이 끊긴 시각) 무렵부터 untilMs(그 빈틈의 끝) 사이의 첫 종료. 없으면 null. */
    static Exit nearest(List<Exit> exits, long gapStartMs, long untilMs) {
        Exit best = null;
        for (Exit x : exits) {
            if (x.atMs < gapStartMs - SLACK_MS || x.atMs > untilMs) continue;
            if (best == null || x.atMs < best.atMs) best = x;
        }
        return best;
    }

    /** ApplicationExitInfo.REASON_* 번호의 이름. 최신 안드로이드에만 있는 번호도 있어 숫자로 적는다. */
    static String name(int reason) {
        switch (reason) {
            case 1: return "exit_self";
            case 2: return "signaled";
            case 3: return "low_memory";
            case 4: return "crash";
            case 5: return "crash_native";
            case 6: return "anr";
            case 7: return "init_failure";
            case 8: return "permission_change";
            case 9: return "excessive_resource";
            case 10: return "user_requested";
            case 11: return "user_stopped";
            case 12: return "dependency_died";
            case 13: return "other";
            case 14: return "freezer";
            case 15: return "package_state_change";
            case 16: return "package_updated";
            default: return "unknown_" + reason;
        }
    }
}
