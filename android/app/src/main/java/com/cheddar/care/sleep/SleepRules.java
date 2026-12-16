package com.cheddar.care.sleep;

import java.time.Instant;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;

/**
 * 30초 칸마다 '잠인가'를 정한다 — 화면·움직임·밝기·소리를 정해진 순서로 본다. 2026-12-06 사용자 결정.
 *
 * 순서(앞의 것이 뒤의 것을 이긴다):
 * 1순위 화면
 *   - 화면을 쓰던 칸은 깸이고, 그 자리에서 '화면이 꺼져 있던 구간'이 끊긴다.
 * 2순위 폰이 움직임 (깸 + 구간을 끊는다)
 *   - 손에 듦: 폰이 눕혀 있지 않고(자세 ±90 안쪽) 움직임이 100(또는 그 밤 중앙값의 1.2배)보다 큼
 *   - 들고 다님: 움직임이 300(또는 중앙값의 3.5배)보다 큰 칸이 4칸(2분) 연속
 *   - 자세가 바뀜: 앞 칸과 자세가 40 이상 차이
 * 3순위 밝기·뒤척임 (깸, 구간은 안 끊는다)
 *   - 불 켜짐: 화면이 위로 놓인 폰의 밝기 50 이상. 어둡다가(5 이하) 밝아졌으면 깸.
 *     처음부터 밝았으면 나중에 어두워질 때 깸으로 보되, 1시간 넘게 밝았으면 불이 꺼질 무렵(앞뒤 10분)에
 *     폰을 쓰거나 든 흔적이 있어야 한다. 그 시간의 절반 넘게 말소리(TV)면 밝기를 쓰지 않는다.
 *   - 엎어 둔 폰을 집을 때 밝음: 밤 9시~새벽 1시에 엎어 둔 폰을 집어 화면을 썼고, 집은 뒤 3초 동안 가장
 *     밝았던 값이 40 이상이면 그 엎어 둔 구간 전체가 깸(불 켠 방에서 폰을 엎어 두고 깨어 있던 것).
 *   - 뒤척임: 눕혀 둔 폰의 순간 움직임이 250(또는 중앙값의 1.4배)보다 큰 칸이 6분 안 간격으로 4번 이상.
 * 4순위 소리보다 센서 (잠으로 되돌린다)
 *   - 말소리가 아닌 큰 소리가 나도 어둡고 폰이 가만히 있으면 잠.
 *   - 말소리(TV)가 나도 폰이 가만히 있고 불 켜짐 깸이 아니면 잠 후보.
 * 5순위 소리
 *   - 그 밖의 칸은 소리 판정(깸이 아니고 말소리가 절반 이하면 잠).
 *
 * 길이 규칙:
 *   - 짧은 확인 잇기: 구간 사이가 5분 이하이고, 양쪽 구간의 잠이 각각 1시간 이상이고, 폰 자세가 같으면(차이 25 이하)
 *     한 구간으로 센다.
 *   - 2시간 규칙: (이어 붙인) 구간의 잠이 2시간이 안 되면 그 구간은 잠이 아니다.
 *   - 묶음: 잠 칸 사이가 1시간 이상 비면 다른 묶음. 2시간 이상인 묶음은 모두 합친다(없으면 가장 긴 것 하나).
 *   - 합친 잠이 2시간 미만이면 결과 없음.
 *
 * 센서 값이 없는 폰·예전 기록은 센서 규칙이 아무 일도 하지 않는다(화면·소리·길이 규칙만 적용).
 * 숫자 기준은 갤럭시 A15 실험(2026-12)과 운영 40밤 기록에서 정했다 — 다른 기종은 그 밤의 중앙값에 비례해 올린다.
 */
final class SleepRules {

    static final int EPOCH_MS = 30_000;
    static final int FLAT_FACE = 90;           // |자세| 가 이 이상이면 눕혀 둔 폰
    static final int HELD_MOVE = 100;          // 손에 듦: 가만히 둔 폰 최대 93, 손에 든 칸 최소 138
    static final double HELD_RATIO = 1.2;
    static final int CARRY_MOVE = 300;
    static final double CARRY_RATIO = 3.5;
    static final int CARRY_RUN = 4;
    static final int FACE_JUMP = 40;
    static final int TOSS_PEAK = 250;          // 뒤척임: 가만히 peak 최대 218, 뒤척임 최소 562
    static final double TOSS_RATIO = 1.4;
    static final int TOSS_GAP = 12;            // 뒤척임 칸 사이 6분 이하
    static final int TOSS_MIN = 4;
    static final int TOSS_JOIN = 30;           // 뒤척임 무리 사이 15분 이하면 하나로
    static final int LIT_LUX = 50;
    static final int DARK_LUX = 5;
    static final int LIGHT_WINDOW = 6;         // 밝기 전환을 볼 앞뒤 3분
    static final int LONG_LIT = 120;           // 처음부터 켜진 불이 1시간을 넘으면
    static final int LIT_END_NEAR = 20;        // 꺼질 무렵 앞뒤 10분 안에 폰을 쓴 흔적이 있어야 깸
    static final int PICKUP_LUX = 40;          // 집은 뒤 3초 최댓값. 실험: 방 불 64 · 스탠드 83 · 불 끔 0~1
    static final int PICKUP_FROM_MINUTE = 21 * 60;
    static final int PICKUP_UNTIL_MINUTE = 60; // 새벽 1시
    static final int FACE_DOWN = -90;
    static final long PICKUP_BEFORE_MS = 30_000L;
    static final long PICKUP_AFTER_MS = 5_000L;
    static final long MERGE_GAP_MS = 5 * 60_000L;
    static final int MERGE_MIN_SLEEP = 120;    // 양쪽 구간 잠 각각 1시간(120칸) 이상
    static final int MERGE_FACE = 25;

    static final class Verdict {
        /** 다듬은 소리 판정. */
        final int[] phases;
        /** 최종 잠 칸 — 결과에 들어가는 묶음 안의 칸만 true. */
        final boolean[] asleep;
        /** 결과에 들어가는 묶음들 {잠든 칸, 마지막 잠 칸, 잠 칸 수}. 결과가 없으면 비어 있다. */
        final List<int[]> bundles;
        /** 길이 규칙(2시간·묶음)을 적용하기 전 잠으로 본 칸 수 — 결과가 없는 밤의 이유를 가리는 데만 쓴다. */
        final int candidateEpochs;

        Verdict(int[] phases, boolean[] asleep, List<int[]> bundles, int candidateEpochs) {
            this.phases = phases;
            this.asleep = asleep;
            this.bundles = bundles;
            this.candidateEpochs = candidateEpochs;
        }

        int sleepEpochs() {
            int s = 0;
            for (int[] b : bundles) s += b[2];
            return s;
        }
    }

    private SleepRules() {}

    /**
     * readings: 칸 끝시각 → 센서 값(없으면 빈 Map). pickups: {집은 시각ms, 집은 뒤 3초 최대 밝기}(없으면 빈 목록).
     */
    static Verdict judge(List<Epoch> E, Map<Long, SensorEpoch.Reading> readings, List<long[]> pickups, ZoneId zone) {
        int n = E.size();
        int[] raw = new int[n];
        for (int i = 0; i < n; i++) raw[i] = E.get(i).phase;
        int[] ph = NightSummary.smooth(raw);

        boolean[] fill = new boolean[n];
        Integer[] lux = new Integer[n], move = new Integer[n], peak = new Integer[n], face = new Integer[n];
        boolean[] speech = new boolean[n];
        for (int i = 0; i < n; i++) {
            Epoch e = E.get(i);
            fill[i] = e.isScreenOnFill();
            speech[i] = e.externalAudioFraction > NightSummary.EXTERNAL_AUDIO_MAX;
            SensorEpoch.Reading r = fill[i] ? null : readings.get(e.endMs);
            if (r != null) {
                lux[i] = r.lux;
                move[i] = r.move;
                peak[i] = r.peak;
                face[i] = r.face;
            }
        }

        boolean[] asleep = new boolean[n], loud = new boolean[n], hard = new boolean[n];
        List<Double> pk = new ArrayList<>(), mv = new ArrayList<>();
        for (int i = 0; i < n; i++) {
            asleep[i] = !fill[i] && ph[i] != Epoch.AWAKE && !speech[i];
            loud[i] = !fill[i] && ph[i] == Epoch.AWAKE && !speech[i];
            hard[i] = fill[i];
            if (peak[i] != null) pk.add((double) peak[i]);
            if (move[i] != null) mv.add((double) move[i]);
        }
        double pkMed = pk.isEmpty() ? 0 : median(pk), mvMed = mv.isEmpty() ? 0 : median(mv);
        double tossThr = Math.max(TOSS_PEAK, TOSS_RATIO * pkMed);
        double heldThr = Math.max(HELD_MOVE, HELD_RATIO * mvMed);
        double carryThr = Math.max(CARRY_MOVE, CARRY_RATIO * mvMed);

        // ── 2순위: 폰이 움직임 ──
        boolean[] flat = new boolean[n], held = new boolean[n], moving = new boolean[n];
        for (int i = 0; i < n; i++) {
            flat[i] = face[i] != null && Math.abs(face[i]) >= FLAT_FACE;
            held[i] = face[i] != null && !flat[i] && move[i] != null && move[i] > heldThr;
            moving[i] = flat[i] && peak[i] != null && peak[i] > tossThr;
        }
        int run = 0;
        for (int i = 0; i < n; i++) {
            run = (move[i] != null && move[i] > carryThr) ? run + 1 : 0;
            if (run >= CARRY_RUN) for (int q = i - run + 1; q <= i; q++) hard[q] = true;
        }
        for (int i = 1; i < n; i++) {
            if (face[i] != null && face[i - 1] != null && Math.abs(face[i] - face[i - 1]) >= FACE_JUMP) hard[i] = true;
        }
        for (int i = 0; i < n; i++) if (held[i]) hard[i] = true;

        // ── 3순위: 뒤척임이 몰린 구간 ──
        boolean[] restless = new boolean[n];
        List<Integer> idx = new ArrayList<>();
        for (int i = 0; i < n; i++) if (moving[i]) idx.add(i);
        List<int[]> spans = new ArrayList<>();
        for (int j = 0; j < idx.size(); ) {
            int k = j;
            while (k + 1 < idx.size() && idx.get(k + 1) - idx.get(k) <= TOSS_GAP && noFill(fill, idx.get(k), idx.get(k + 1))) k++;
            if (k - j + 1 >= TOSS_MIN) {
                int[] lastSpan = spans.isEmpty() ? null : spans.get(spans.size() - 1);
                if (lastSpan != null && idx.get(j) - lastSpan[1] <= TOSS_JOIN && noFill(fill, lastSpan[1], idx.get(j))) {
                    lastSpan[1] = idx.get(k);
                } else {
                    spans.add(new int[] { idx.get(j), idx.get(k) });
                }
            }
            j = k + 1;
        }
        for (int[] s : spans) {
            for (int q = s[0]; q <= s[1]; q++) {
                restless[q] = true;
                asleep[q] = false;
            }
        }

        // ── 3순위: 불 켜짐 ──
        boolean[] lit = new boolean[n], dark = new boolean[n], litAwake = new boolean[n];
        for (int i = 0; i < n; i++) {
            boolean up = lux[i] != null && face[i] != null && face[i] >= FLAT_FACE;
            lit[i] = up && lux[i] >= LIT_LUX;
            dark[i] = up && lux[i] <= DARK_LUX;
        }
        for (int i = 0; i < n; ) {
            if (!lit[i]) { i++; continue; }
            int j = i;
            while (j + 1 < n && (lit[j + 1] || fill[j + 1] || held[j + 1])) j++;
            while (!lit[j]) j--;
            boolean stepUp = false, seenBefore = false;
            for (int q = Math.max(0, i - LIGHT_WINDOW); q < i; q++) {
                if (fill[q]) continue;
                if (dark[q]) stepUp = true;
                if (dark[q] || lit[q]) seenBefore = true;
            }
            boolean fromStart = !seenBefore && darkWithin(dark, fill, j + 1, LIGHT_WINDOW);
            if (fromStart && j - i + 1 > LONG_LIT) {
                boolean used = false;
                for (int q = Math.max(i, j - LIT_END_NEAR); q < Math.min(n, j + LIT_END_NEAR + 1); q++) {
                    if (hard[q]) { used = true; break; } // hard 에 화면 사용·손에 듦·자세 바뀜이 모두 들어 있다
                }
                fromStart = used;
            }
            if (fromStart) {
                int rec = 0, sp = 0;
                for (int q = i; q <= j; q++) {
                    if (fill[q]) continue;
                    rec++;
                    if (speech[q]) sp++;
                }
                if (rec > 0 && sp * 2 > rec) fromStart = false; // TV 를 켜 놓고 잠든 것
            }
            if (stepUp || fromStart) {
                for (int q = i; q <= j; q++) {
                    if (fill[q]) continue;
                    litAwake[q] = true;
                    asleep[q] = false;
                }
            }
            i = j + 1;
        }

        // ── 3순위: 엎어 둔 폰을 집을 때 밝음 ──
        boolean[] pickAwake = new boolean[n];
        if (!pickups.isEmpty()) {
            for (int i = 1; i < n; i++) {
                if (!fill[i] || fill[i - 1]) continue;
                if (!inPickupHours(E.get(i).endMs - EPOCH_MS, zone)) continue;
                if (pickupLux(pickups, E.get(i - 1).endMs - PICKUP_BEFORE_MS, E.get(i).endMs + PICKUP_AFTER_MS) < PICKUP_LUX) continue;
                int k = i - 1;
                while (k >= 0 && !fill[k]) k--;
                List<Double> faces = new ArrayList<>();
                for (int q = k + 1; q < i; q++) if (face[q] != null) faces.add((double) face[q]);
                if (faces.isEmpty() || median(faces) > FACE_DOWN) continue;
                for (int q = k + 1; q < i; q++) pickAwake[q] = true;
            }
        }

        // ── 4순위: 소리보다 센서 ──
        for (int i = 0; i < n; i++) {
            if (fill[i] || peak[i] == null || move[i] == null) continue;
            boolean still = !restless[i] && peak[i] <= tossThr && move[i] <= heldThr;
            if (!still || litAwake[i]) continue;
            if (loud[i] && !lit[i]) asleep[i] = true;
            if (speech[i]) asleep[i] = true;
        }
        for (int i = 0; i < n; i++) if (hard[i] || pickAwake[i]) asleep[i] = false;

        int candidateEpochs = 0;
        for (boolean a : asleep) if (a) candidateEpochs++;

        // ── 길이 규칙: 구간 → 짧은 확인 잇기 → 2시간 ──
        List<int[]> seg = new ArrayList<>();      // {첫 칸, 마지막 칸, 잠 칸 수, 무리 번호}
        List<Double> segFace = new ArrayList<>(); // 구간의 자세 중앙값(없으면 NaN)
        int from = -1;
        for (int i = 0; i <= n; i++) {
            boolean boundary = i == n || hard[i]
                || (i > 0 && E.get(i).endMs - E.get(i - 1).endMs > NightSummary.STRETCH_BREAK_MS);
            if (boundary && from >= 0) {
                int sleep = 0;
                List<Double> faces = new ArrayList<>();
                for (int k = from; k < i; k++) {
                    if (asleep[k]) sleep++;
                    if (face[k] != null) faces.add((double) face[k]);
                }
                seg.add(new int[] { from, i - 1, sleep, seg.size() });
                segFace.add(faces.isEmpty() ? Double.NaN : median(faces));
                from = -1;
            }
            if (i < n && !hard[i] && from < 0) from = i;
        }
        for (int x = 1; x < seg.size(); x++) {
            int[] s = seg.get(x), q = seg.get(x - 1);
            long gap = E.get(s[0]).endMs - EPOCH_MS - E.get(q[1]).endMs;
            double df = Math.abs(segFace.get(x) - segFace.get(x - 1)); // 한쪽이라도 NaN 이면 비교가 거짓
            if (gap <= MERGE_GAP_MS && Math.min(s[2], q[2]) >= MERGE_MIN_SLEEP && df <= MERGE_FACE) s[3] = q[3];
        }
        int[] groupSleep = new int[seg.size()];
        for (int[] s : seg) groupSleep[s[3]] += s[2];
        for (int[] s : seg) {
            if (groupSleep[s[3]] * (EPOCH_MS / 1000) / 60 < NightSummary.MIN_STRETCH_SLEEP_MINUTES) {
                for (int k = s[0]; k <= s[1]; k++) asleep[k] = false;
            }
        }

        // ── 묶음: 1시간 이상 끊기면 다른 묶음, 2시간 이상인 묶음은 모두 합친다 ──
        List<int[]> all = bundles(E, asleep);
        List<int[]> big = new ArrayList<>();
        int[] longest = null;
        for (int[] b : all) {
            if (b[2] * (EPOCH_MS / 1000) / 60 >= NightSummary.MIN_SLEEP_MINUTES) big.add(b);
            if (longest == null || b[2] > longest[2]) longest = b;
        }
        if (big.isEmpty() && longest != null) big.add(longest);
        int total = 0;
        for (int[] b : big) total += b[2];
        if (total * (EPOCH_MS / 1000) / 60 < NightSummary.MIN_SLEEP_MINUTES) big = new ArrayList<>();

        boolean[] keep = new boolean[n];
        for (int[] b : big) for (int k = b[0]; k <= b[1]; k++) keep[k] = asleep[k];
        return new Verdict(ph, keep, big, candidateEpochs);
    }

    /** 잠 칸을 1시간 끊김 기준으로 묶는다 — {잠든 칸(10칸 연속의 시작), 마지막 잠 칸, 그 사이 잠 칸 수}. */
    static List<int[]> bundles(List<Epoch> E, boolean[] asleep) {
        int n = E.size();
        List<int[]> res = new ArrayList<>();
        int from = -1, last = -1;
        for (int i = 0; i <= n; i++) {
            boolean end = i == n;
            if (!end && !asleep[i]) continue;
            boolean split = !end && last >= 0 && (E.get(i).endMs - EPOCH_MS) - E.get(last).endMs >= NightSummary.SPLIT_GAP_MS;
            if ((end || split) && from >= 0) {
                int onset = onsetIn(asleep, from, last);
                if (onset >= 0) {
                    int sleep = 0;
                    for (int k = onset; k <= last; k++) if (asleep[k]) sleep++;
                    res.add(new int[] { onset, last, sleep });
                }
                from = -1;
            }
            if (end) break;
            if (from < 0) from = i;
            last = i;
        }
        return res;
    }

    private static int onsetIn(boolean[] asleep, int from, int to) {
        int run = 0;
        for (int i = from; i <= to; i++) {
            run = asleep[i] ? run + 1 : 0;
            if (run >= NightSummary.ONSET_RUN) return i - NightSummary.ONSET_RUN + 1;
        }
        return -1;
    }

    /** a..b 사이(양 끝 포함)에 화면을 쓰던 칸이 없는지. */
    private static boolean noFill(boolean[] fill, int a, int b) {
        for (int q = a; q <= b; q++) if (fill[q]) return false;
        return true;
    }

    /** from 부터 화면을 안 쓰던 칸 count 개 안에 어두운 칸이 있는지. */
    private static boolean darkWithin(boolean[] dark, boolean[] fill, int from, int count) {
        int seen = 0;
        for (int q = from; q < dark.length && seen < count; q++) {
            if (fill[q]) continue;
            seen++;
            if (dark[q]) return true;
        }
        return false;
    }

    private static boolean inPickupHours(long ms, ZoneId zone) {
        ZonedDateTime t = Instant.ofEpochMilli(ms).atZone(zone);
        int minute = t.getHour() * 60 + t.getMinute();
        return minute >= PICKUP_FROM_MINUTE || minute <= PICKUP_UNTIL_MINUTE;
    }

    /** [from, to] 사이에 집은 기록 가운데 가장 밝았던 값. 없으면 -1. */
    private static long pickupLux(List<long[]> pickups, long from, long to) {
        long best = -1;
        for (long[] p : pickups) if (p[0] >= from && p[0] <= to && p[1] > best) best = p[1];
        return best;
    }

    static double median(List<Double> values) {
        List<Double> v = new ArrayList<>(values);
        Collections.sort(v);
        int mid = v.size() / 2;
        return v.size() % 2 == 1 ? v.get(mid) : (v.get(mid - 1) + v.get(mid)) / 2.0;
    }
}
