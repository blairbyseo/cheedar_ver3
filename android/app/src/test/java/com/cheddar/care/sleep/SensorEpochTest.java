package com.cheddar.care.sleep;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.Test;

/** 밝기·움직임 센서 기록(SensorEpoch) — 기록 전용이라 판정 테스트와 따로 둔다. */
public class SensorEpochTest {

    private static final float G = SensorEpoch.GRAVITY;

    @Test
    public void noSensorValuesGivesEmptyReading() {
        SensorEpoch.Reading r = new SensorEpoch().take();
        assertTrue(r.isEmpty());
    }

    @Test
    public void lightIsAveragedAndCarriedOverWhenUnchanged() {
        SensorEpoch s = new SensorEpoch();
        s.onLight(10f);
        s.onLight(30f);
        assertEquals(Integer.valueOf(20), s.take().lux);
        // 밝기가 안 바뀌면 센서가 값을 다시 안 준다 — 마지막 값이 그대로인 것
        assertEquals(Integer.valueOf(30), s.take().lux);
        // 새로 시작하면 이전 값은 잊는다
        s.reset();
        assertNull(s.take().lux);
    }

    @Test
    public void stillPhoneFaceUpHasNoMovement() {
        SensorEpoch s = new SensorEpoch();
        for (int i = 0; i < 150; i++) s.onAccel(0f, 0f, G);
        SensorEpoch.Reading r = s.take();
        assertEquals(Integer.valueOf(0), r.move);
        assertEquals(Integer.valueOf(0), r.peak);
        assertEquals(Integer.valueOf(100), r.face);
    }

    @Test
    public void faceDownPhoneReadsMinusHundred() {
        SensorEpoch s = new SensorEpoch();
        for (int i = 0; i < 10; i++) s.onAccel(0f, 0f, -G);
        assertEquals(Integer.valueOf(-100), s.take().face);
    }

    @Test
    public void oneJoltShowsInPeakMoreThanInAverage() {
        SensorEpoch s = new SensorEpoch();
        for (int i = 0; i < 100; i++) s.onAccel(0f, 0f, G);
        s.onAccel(2f, 0f, G); // 한 번 흔들림: 2 m/s²
        for (int i = 0; i < 49; i++) s.onAccel(2f, 0f, G);
        SensorEpoch.Reading r = s.take();
        assertEquals(Integer.valueOf(2000), r.peak);
        assertTrue("평균은 훨씬 작다: " + r.move, r.move > 0 && r.move < 300);
    }

    @Test
    public void movementAcrossEpochBoundaryIsCounted() {
        SensorEpoch s = new SensorEpoch();
        s.onAccel(0f, 0f, G);
        s.take();
        s.onAccel(1f, 0f, G); // 앞 칸의 마지막 값과 비교된다
        assertEquals(Integer.valueOf(1000), s.take().peak);
    }

    @Test
    public void lineRoundTripKeepsNulls() {
        SensorEpoch.Reading r = new SensorEpoch.Reading(12, null, 300, -97);
        String line = r.toLine(1234L);
        assertEquals("S,1234,12,x,300,-97", line);
        Map.Entry<Long, SensorEpoch.Reading> back = SensorEpoch.Reading.fromLine(line);
        assertEquals(Long.valueOf(1234L), back.getKey());
        assertEquals(Integer.valueOf(12), back.getValue().lux);
        assertNull(back.getValue().move);
        assertEquals(Integer.valueOf(-97), back.getValue().face);
        // 판정 줄·사건 줄·깨진 줄은 센서 줄이 아니다
        assertNull(SensorEpoch.Reading.fromLine("1234,1,0.01,1.0E-5,0.0,0.0"));
        assertNull(SensorEpoch.Reading.fromLine("S,1234,12,x"));
        // 센서 줄·사건 줄은 판정 줄로 읽히지 않는다
        assertNull(Epoch.fromLine(line));
        assertNull(Epoch.fromLine("E,1234,0,15000"));
    }

    @Test
    public void seriesJsonLinesUpWithEpochs() {
        List<Epoch> epochs = new ArrayList<>();
        epochs.add(new Epoch(1_000_000L, Epoch.LIGHT, 0.01f, 4e-6f, 0.25f, 4f, 0.2f));
        epochs.add(new Epoch(1_030_000L, Epoch.AWAKE, 0f, 0f, 0f)); // 화면 켜짐 칸
        epochs.add(new Epoch(1_060_000L, Epoch.DEEP, 0.003f, 1e-6f, 0f)); // 숨이 안 잡힌 칸
        Map<Long, SensorEpoch.Reading> readings = new HashMap<>();
        readings.put(1_000_000L, new SensorEpoch.Reading(12, 35, 80, 98));
        readings.put(1_060_000L, new SensorEpoch.Reading(0, null, null, -97));

        assertEquals(
            "{\"v\":2,\"start_ms\":1000000,\"t\":[0,30,60],\"phase\":[1,-1,2],\"lux\":[12,null,0],"
                + "\"move\":[35,null,null],\"peak\":[80,null,null],\"face\":[98,null,-97],"
                + "\"rms\":[10000,null,3000],\"rms_sd\":[2000,null,1000],\"speech\":[250,null,0],"
                + "\"breath_ms\":[4000,null,null],\"breath_cv\":[200,null,null]}",
            SensorEpoch.seriesJson(epochs, readings));
    }

    @Test
    public void seriesJsonCarriesPickupLightOnlyWhenThereIsOne() {
        List<Epoch> epochs = new ArrayList<>();
        epochs.add(new Epoch(1_000_000L, Epoch.DEEP, 0.01f, 1e-5f, 0f));
        epochs.add(new Epoch(1_030_000L, Epoch.DEEP, 0.01f, 1e-5f, 0f));
        List<long[]> pickups = new ArrayList<>();
        assertTrue(!SensorEpoch.seriesJson(epochs, new HashMap<>(), pickups).contains("pick"));
        pickups.add(new long[] { 1_042_400L, 64 }); // 첫 칸 끝에서 42.4초 뒤, 최대 밝기 64
        assertTrue(SensorEpoch.seriesJson(epochs, new HashMap<>(), pickups).endsWith(",\"pick\":[[42,64]]}"));
    }

    @Test
    public void seriesJsonWithoutSensorsStillCarriesSound() {
        List<Epoch> epochs = new ArrayList<>();
        epochs.add(new Epoch(1_000_000L, Epoch.LIGHT, 0.01f, 1e-6f, 0f));
        String json = SensorEpoch.seriesJson(epochs, new HashMap<>()); // 센서가 없는 폰
        assertTrue(json, json.contains("\"lux\":[null]") && json.contains("\"rms\":[10000]"));
        assertNull(SensorEpoch.seriesJson(new ArrayList<>(), new HashMap<>()));
    }
}
