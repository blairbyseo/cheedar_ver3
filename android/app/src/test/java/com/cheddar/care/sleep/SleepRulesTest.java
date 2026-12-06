package com.cheddar.care.sleep;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.zip.GZIPInputStream;
import org.junit.Test;

/** 화면·움직임·밝기·소리 우선순위 규칙(SleepRules, 2026-12-06). */
public class SleepRulesTest {

    private static final ZoneId SEOUL = ZoneId.of("Asia/Seoul");
    /** 2026-11-08 밤 9시. */
    private static final long NINE_PM = ZonedDateTime.of(2026, 11, 8, 21, 0, 0, 0, SEOUL).toInstant().toEpochMilli();

    private final List<Epoch> night = new ArrayList<>();
    private final Map<Long, SensorEpoch.Reading> sensors = new HashMap<>();
    private final List<long[]> pickups = new ArrayList<>();
    private long t = NINE_PM;

    /** 마이크로 잰 칸 minutes 분. speech=true 면 말소리(TV)가 대부분. */
    private void rec(int minutes, int phase, boolean speech, int lux, int move, int peak, int face) {
        for (int i = 0; i < minutes * 2; i++) {
            t += 30_000;
            night.add(new Epoch(t, phase, 0.01f, 1e-5f, speech ? 0.7f : 0f));
            sensors.put(t, new SensorEpoch.Reading(lux, move, peak, face));
        }
    }

    /** 조용하고 어둡고 폰이 가만히 놓인 칸. */
    private void quiet(int minutes, int face) {
        rec(minutes, Epoch.DEEP, false, 0, 40, 120, face);
    }

    /** 화면을 쓴 시간. */
    private void use(int minutes) {
        night.addAll(SleepAuto.awakeFill(t, t + minutes * 60_000L));
        t += minutes * 60_000L;
    }

    private NightSummary.Result result() {
        return NightSummary.compute("s", night, Collections.emptyList(), sensors, pickups, false, SEOUL);
    }

    @Test
    public void phoneInHandIsAwakeEvenWhenQuiet() {
        // 조용한 방에서 3시간 폰을 손에 들고(세워짐·흔들림) 있다가 → 내려놓고 4시간 잠
        rec(180, Epoch.DEEP, false, 0, 200, 400, 30);
        long putDown = t;
        quiet(240, 100);
        NightSummary.Result r = result();
        // 내려놓는 순간의 한 칸(자세가 바뀜)까지 깸 — 그다음 칸부터 잠
        assertEquals("손에 든 3시간은 조용해도 잠이 아니다", 239, r.asleepMinutes);
        assertEquals(putDown + 30_000, r.bedStartMs);
    }

    @Test
    public void carriedPhoneBreaksTheStretch() {
        // 잠 100분 → 폰이 10분 실려 다님 → 잠 100분: 끊겨서 둘 다 2시간 미만 → 결과 없음
        quiet(100, 100);
        rec(10, Epoch.DEEP, false, 0, 900, 2000, 100);
        quiet(100, 100);
        assertNull(result());
    }

    @Test
    public void faceDownPhonePickedUpInABrightRoomWasAwake() {
        // 밤 9시~12시 폰을 엎어 두고 조용히 공부 → 12시에 폰을 집어 5분 사용 → 6시간 잠
        quiet(180, -100);
        long pickedAt = t + 2_000;
        use(5);
        long sleepStart = t;
        quiet(360, 100);

        pickups.add(new long[] { pickedAt, 64 }); // 집은 뒤 3초 최대 밝기 64 = 불 켠 방
        NightSummary.Result bright = result();
        assertEquals(360, bright.asleepMinutes);
        assertEquals(sleepStart, bright.bedStartMs);

        pickups.clear();
        pickups.add(new long[] { pickedAt, 1 }); // 어두운 방에서 집었다 = 자다 깬 것
        NightSummary.Result dark = result();
        assertEquals(540, dark.asleepMinutes);
        assertEquals(NINE_PM, dark.bedStartMs);
    }

    @Test
    public void brightPickupAfterOneAmIsIgnored() {
        // 새벽 3시에 집었을 때 밝은 건 자다 깨서 불을 켠 것일 수 있다 — 밤 9시~새벽 1시에만 쓴다
        quiet(360, -100);
        pickups.add(new long[] { t + 2_000, 300 });
        use(5);
        quiet(180, -100);
        assertEquals(540, result().asleepMinutes);
    }

    @Test
    public void lightTurnedOnInTheNightIsAwakeButDoesNotBreakTheStretch() {
        // 잠 3시간 → 불 켜고 20분(폰은 안 만짐) → 잠 3시간
        quiet(180, 100);
        rec(20, Epoch.DEEP, false, 200, 40, 120, 100);
        quiet(180, 100);
        NightSummary.Result r = result();
        assertEquals(360, r.asleepMinutes);
        assertEquals(20, r.awakeMinutes);
    }

    @Test
    public void tvSoundWithStillPhoneCountsAsSleep() {
        // TV 를 켜 놓고 잠듦: 말소리 3시간 + 조용한 3시간, 폰은 내내 가만히
        rec(180, Epoch.LIGHT, true, 0, 40, 120, 100);
        quiet(180, 100);
        assertEquals(360, result().asleepMinutes);
        // 센서 값이 없는 폰은 예전처럼 말소리 시간을 잠으로 치지 않는다
        NightSummary.Result old = NightSummary.compute("s", night, false, SEOUL);
        assertEquals(180, old.asleepMinutes);
    }

    @Test
    public void loudNoiseInADarkStillRoomCountsAsSleep() {
        // 선풍기·빗소리처럼 말소리가 아닌 큰 소리 3시간 — 어둡고 폰이 안 움직이면 잠
        rec(180, Epoch.AWAKE, false, 0, 40, 120, 100);
        assertEquals(180, result().asleepMinutes);
        // 같은 소리인데 뒤척임이 이어지면 깸
        night.clear();
        sensors.clear();
        t = NINE_PM;
        for (int i = 0; i < 45; i++) {
            rec(3, Epoch.AWAKE, false, 0, 40, 120, 100);
            rec(1, Epoch.AWAKE, false, 0, 60, 900, 100);
        }
        assertNull(result());
    }

    @Test
    public void shortClockCheckJoinsTwoLongStretches() {
        // 잠 90분 → 시계만 1분 보고 → 잠 100분, 폰 자세 그대로: 한 구간으로 이어 2시간 규칙을 넘긴다
        quiet(90, 100);
        use(1);
        quiet(100, 100);
        assertEquals(190, result().asleepMinutes);
        // 자세가 달라졌으면(폰을 옮김) 잇지 않는다
        night.clear();
        sensors.clear();
        t = NINE_PM;
        quiet(90, 100);
        use(1);
        quiet(100, -100);
        assertNull(result());
    }

    /**
     * 케이스 41개(가정으로 만든 밤, docs/수면_판정_규칙_케이스_정리)를 규칙 시안(파이썬)과 똑같이 판정하는지.
     * 파일 형식: "#C,케이스,폰 위치,잠든 시각ms,일어난 시각ms,잔 분"(잠 없음은 none) 뒤에 칸마다
     * "끝시각,판정,말소리(0/1),밝기,움직임,최대움직임,자세" 또는 화면 사용 "끝시각,F,집을 때 밝기".
     */
    @Test
    public void matchesTheReferenceRulesOnAllCases() throws Exception {
        InputStream in = getClass().getResourceAsStream("/sleep_rule_cases.txt.gz");
        assertNotNull(in);
        int cases = 0;
        List<String> wrong = new ArrayList<>();
        try (BufferedReader r = new BufferedReader(new InputStreamReader(new GZIPInputStream(in), StandardCharsets.UTF_8))) {
            String header = null;
            String line;
            while (true) {
                line = r.readLine();
                if (line == null || line.startsWith("#C,")) {
                    if (header != null) {
                        cases++;
                        String got = describe(result());
                        String want = header.substring(header.indexOf(',', header.indexOf(',', 3) + 1) + 1);
                        if (!want.equals(got)) wrong.add(header + " → " + got);
                    }
                    if (line == null) break;
                    header = line;
                    night.clear();
                    sensors.clear();
                    pickups.clear();
                    continue;
                }
                String[] p = line.split(",", -1);
                long end = Long.parseLong(p[0]);
                if ("F".equals(p[1])) {
                    night.add(new Epoch(end, Epoch.AWAKE, 0f, 0f, 0f));
                    if (!p[2].isEmpty()) pickups.add(new long[] { end - 30_000, Long.parseLong(p[2]) });
                } else {
                    night.add(new Epoch(end, Integer.parseInt(p[1]), 0.01f, 1e-5f, "1".equals(p[2]) ? 0.7f : 0f));
                    sensors.put(end, new SensorEpoch.Reading(Integer.valueOf(p[3]), Integer.valueOf(p[4]),
                        Integer.valueOf(p[5]), Integer.valueOf(p[6])));
                }
            }
        }
        assertTrue("케이스 수 " + cases, cases >= 41);
        assertTrue(wrong.size() + "개 다름: " + wrong, wrong.isEmpty());
    }

    private static String describe(NightSummary.Result r) {
        return r == null ? "none" : r.bedStartMs + "," + r.wakeEndMs + "," + r.asleepMinutes;
    }
}
