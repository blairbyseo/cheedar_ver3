package com.cheddar.care.sleep;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertNull;

import org.junit.Test;

/** 엎어 둔 폰을 집는 순간의 밝기(PickupLight). */
public class PickupLightTest {

    private static final float G = SensorEpoch.GRAVITY;

    @Test
    public void keepsTheBrightestValueOfTheFirstThreeSeconds() {
        PickupLight p = new PickupLight();
        p.onLight(0f, 0);
        for (long t = 0; t <= 10_000; t += 200) assertNull(p.onAccel(-G, t)); // 10초 엎어져 있음
        assertNull(p.onAccel(0.2f * G, 10_200));                               // 집어 듦
        assertNull(p.onLight(50f, 10_600));
        assertNull(p.onLight(64f, 11_800));
        assertNull(p.onAccel(0.9f * G, 13_000));
        // 3초가 지난 뒤의 값(화면 밝기·다른 방)은 넣지 않는다
        assertArrayEquals(new long[] { 10_200, 64 }, p.onLight(300f, 13_400));
        assertNull(p.onAccel(0.9f * G, 14_000));
    }

    @Test
    public void darkRoomGivesZero() {
        // 어두운 방: 조도센서는 값이 안 바뀌면 다시 알려 주지 않는다 — 집기 전 마지막 값 0 이 남는다
        PickupLight p = new PickupLight();
        p.onLight(0f, 0);
        for (long t = 0; t <= 6_000; t += 200) p.onAccel(-G, t);
        assertNull(p.onAccel(0f, 6_200));
        assertArrayEquals(new long[] { 6_200, 0 }, p.onAccel(G, 9_400));
    }

    @Test
    public void briefFlipOrUnknownLightIsNotAPickup() {
        PickupLight p = new PickupLight();
        p.onLight(0f, 0);
        for (long t = 0; t <= 2_000; t += 200) p.onAccel(-G, t); // 2초만 엎어짐
        p.onAccel(G, 2_200);
        assertNull(p.onAccel(G, 6_000));
        assertNull(p.flush());

        PickupLight noLight = new PickupLight(); // 조도센서가 없는 폰
        for (long t = 0; t <= 6_000; t += 200) noLight.onAccel(-G, t);
        noLight.onAccel(G, 6_200);
        assertNull(noLight.onAccel(G, 9_400));
    }

    @Test
    public void flushClosesAnOpenWindow() {
        // 집고 1초 만에 센서를 끄게 되면 그때까지의 값으로 남긴다
        PickupLight p = new PickupLight();
        p.onLight(0f, 0);
        for (long t = 0; t <= 6_000; t += 200) p.onAccel(-G, t);
        p.onAccel(0f, 6_200);
        p.onLight(45f, 6_800);
        assertArrayEquals(new long[] { 6_200, 45 }, p.flush());
        assertNull(p.flush());
    }
}
