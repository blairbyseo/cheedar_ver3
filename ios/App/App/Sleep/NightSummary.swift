import Foundation

/*
 * Smoothing adapted from DeltaSleep (https://github.com/ntufar/DeltaSleep),
 * app/.../apnea/NightSummarizer.kt (smoothPhases, sleep epoch rule)
 * MIT License · Copyright (c) 2026 Nicolai Tufar
 *
 * 안드로이드 NightSummary.java 를 그대로 옮겼다. 규칙 설명은 그 파일 머리말 참고 —
 * 5칸 중앙값 다듬기, 화면이 꺼져 있던 한 구간의 잠이 2시간 미만이면 잠 아님, 1시간 넘게 끊기면
 * 다른 묶음(가장 긴 묶음 하나만), 5분 연속 잠 = 잠든 시각, 잔 시간 2시간 미만이면 결과 없음.
 */
enum NightSummary {
    static let smoothHalfWidth = 2
    static let onsetRun = 10
    static let externalAudioMax: Float = 0.5
    static let epochSeconds = 30
    static let splitGapMs: Int64 = 60 * 60 * 1000
    static let minSleepMinutes = 120
    static let minStretchSleepMinutes = 120
    static let stretchBreakMs: Int64 = 90_000
    static let remSuppressMs: Int64 = 60 * 60 * 1000
    static let remMinRun = 4
    static let awakeningMinRun = 2

    struct Result {
        let sessionId: String
        let day: String
        let asleepMinutes: Int
        let bedStartMs: Int64
        let wakeEndMs: Int64
        let interrupted: Bool
        let epochCount: Int
        let deepMinutes: Int
        let lightMinutes: Int
        let remMinutes: Int
        let awakeMinutes: Int
        let awakenings: Int
        let sleepEfficiency: Int
        /// 회/분. 숨 주기가 한 칸도 안 잡혔으면 nil.
        let breathingRate: Float?
        let breathingDetectedPct: Int
        let apneaCount: Int
        let hypopneaCount: Int
    }

    /// 앞뒤 5칸 중앙값. 칸이 5개 미만이면 그대로.
    static func smooth(_ phases: [Int]) -> [Int] {
        let n = phases.count
        var out = phases
        let w = smoothHalfWidth
        if n < 2 * w + 1 { return out }
        for i in w..<(n - w) {
            let window = phases[(i - w)...(i + w)].sorted()
            out[i] = window[window.count / 2]
        }
        return out
    }

    /// events: (가운데 시각ms, 종류(0 무호흡·1 저호흡)).
    static func compute(sessionId: String, epochs: [SleepEpoch], events: [(midMs: Int64, type: Int64)] = [],
                        interrupted: Bool, cal: Calendar = SleepAuto.calendar) -> Result? {
        let n = epochs.count
        if n == 0 { return nil }

        let phases = smooth(epochs.map { $0.phase })
        let epochMs = Int64(epochSeconds) * 1000

        var asleep = (0..<n).map { phases[$0] != SleepEpoch.awake && epochs[$0].externalAudioFraction <= externalAudioMax }

        // 화면이 계속 꺼져 있던 한 구간 안의 잠 칸이 모두 합쳐 2시간이 안 되면 잠으로 치지 않는다
        var stretchFrom = -1
        for i in 0...n {
            let boundary = i == n || epochs[i].isScreenOnFill
                || (i > 0 && epochs[i].endMs - epochs[i - 1].endMs > stretchBreakMs)
            if boundary && stretchFrom >= 0 {
                var sleep = 0
                for k in stretchFrom..<i where asleep[k] { sleep += 1 }
                if sleep * epochSeconds / 60 < minStretchSleepMinutes {
                    for k in stretchFrom..<i { asleep[k] = false }
                }
                stretchFrom = -1
            }
            if i < n && !epochs[i].isScreenOnFill && stretchFrom < 0 { stretchFrom = i }
        }

        // 잠 칸을 '묶음'으로 나눈다 — 잠 칸 사이가 1시간 이상 비면 다른 묶음
        var bestOnset = -1
        var bestWake = -1
        var bestSleep = 0
        var from = -1
        var last = -1
        for i in 0...n {
            let end = i == n
            if !end && !asleep[i] { continue }
            let split = !end && last >= 0 && (epochs[i].endMs - epochMs) - epochs[last].endMs >= splitGapMs
            if (end || split) && from >= 0 {
                let onset = onsetIn(asleep, from, last)
                if onset >= 0 {
                    var sleep = 0
                    for k in onset...last where asleep[k] { sleep += 1 }
                    if sleep > bestSleep {
                        bestSleep = sleep
                        bestOnset = onset
                        bestWake = last
                    }
                }
                from = -1
            }
            if end { break }
            if from < 0 { from = i }
            last = i
        }
        if bestOnset < 0 { return nil }

        let minutes = bestSleep * epochSeconds / 60
        if minutes < minSleepMinutes { return nil }

        let bedStart = epochs[bestOnset].endMs - epochMs
        let wakeEnd = epochs[bestWake].endMs
        let day = dayString(wakeEnd, cal: cal)

        // ── 단계별 시간 (렘 후처리 — DeltaSleep NightSummarizer.smoothPhases 2·3단계) ──
        var stage = phases
        for k in bestOnset...bestWake where stage[k] == SleepEpoch.rem && epochs[k].endMs - bedStart <= remSuppressMs {
            stage[k] = SleepEpoch.light
        }
        var i = bestOnset
        while i <= bestWake {
            if stage[i] != SleepEpoch.rem { i += 1; continue }
            var j = i
            while j <= bestWake && stage[j] == SleepEpoch.rem { j += 1 }
            if j - i < remMinRun {
                let fill = i > 0 ? stage[i - 1] : (j < n ? stage[j] : SleepEpoch.light)
                for k in i..<j { stage[k] = fill }
            }
            i = j
        }
        var deep = 0, rem = 0, awakeEpochs = 0, awakenings = 0, run = 0
        var breathEpochs = 0
        var bpms: [Float] = []
        for k in bestOnset...bestWake {
            if !asleep[k] {
                awakeEpochs += 1
                run += 1
                continue
            }
            if run >= awakeningMinRun { awakenings += 1 }
            run = 0
            if stage[k] == SleepEpoch.deep { deep += 1 } else if stage[k] == SleepEpoch.rem { rem += 1 }
            let period = epochs[k].breathPeriodS
            if period > 0 {
                breathEpochs += 1
                bpms.append(60 / period)
            }
        }
        var breathingRate: Float?
        if !bpms.isEmpty {
            bpms.sort()
            let mid = bpms.count / 2
            let med: Float = bpms.count % 2 == 1 ? bpms[mid] : (bpms[mid - 1] + bpms[mid]) / 2
            breathingRate = Float(javaRound(med * 10)) / 10
        }
        let breathPct = javaRound(Float(breathEpochs) * 100 / Float(bestSleep))
        let spanMin = Double(wakeEnd - bedStart) / 60_000.0
        let efficiency = spanMin > 0 ? Int(min(100, javaRound(Double(minutes) * 100.0 / spanMin))) : 0

        // ── 무호흡·저호흡: 가운데 시각이 이 묶음의 잠 칸에 들어가는 사건만 ──
        var apnea = 0, hypopnea = 0
        for ev in events {
            let k = epochIndexAt(epochs, ev.midMs)
            if k < bestOnset || k > bestWake || !asleep[k] { continue }
            if ev.type == BreathingTracker.eventApnea { apnea += 1 } else if ev.type == BreathingTracker.eventHypopnea { hypopnea += 1 }
        }

        // 30초 칸 단위 합산이라 분은 내림 — 깊은+얕은+렘 = 잔 분이 되도록 나머지를 얕은 잠에
        let deepMin = deep * epochSeconds / 60
        let remMin = rem * epochSeconds / 60
        let lightMin = max(0, minutes - deepMin - remMin)
        return Result(sessionId: sessionId, day: day, asleepMinutes: minutes, bedStartMs: bedStart, wakeEndMs: wakeEnd,
                      interrupted: interrupted, epochCount: n, deepMinutes: deepMin, lightMinutes: lightMin, remMinutes: remMin,
                      awakeMinutes: awakeEpochs * epochSeconds / 60, awakenings: awakenings, sleepEfficiency: efficiency,
                      breathingRate: breathingRate, breathingDetectedPct: breathPct, apneaCount: apnea, hypopneaCount: hypopnea)
    }

    /// 시각 t 가 들어가는 칸 번호 — 칸 i 는 (끝시각 − 30초, 끝시각]. 없으면 -1.
    static func epochIndexAt(_ epochs: [SleepEpoch], _ t: Int64) -> Int {
        var lo = 0, hi = epochs.count - 1, ans = -1
        while lo <= hi {
            let mid = (lo + hi) / 2
            if epochs[mid].endMs >= t { ans = mid; hi = mid - 1 } else { lo = mid + 1 }
        }
        if ans < 0 { return -1 }
        return epochs[ans].endMs - Int64(epochSeconds) * 1000 < t ? ans : -1
    }

    /// [from, to] 안에서 잠 칸이 10칸(5분) 연속되는 첫 구간의 시작. 없으면 -1.
    private static func onsetIn(_ asleep: [Bool], _ from: Int, _ to: Int) -> Int {
        var run = 0
        if from > to { return -1 }
        for i in from...to {
            run = asleep[i] ? run + 1 : 0
            if run >= onsetRun { return i - onsetRun + 1 }
        }
        return -1
    }

    /// 기기 날짜 "YYYY-MM-DD" (안드로이드 LocalDate.toString 과 같은 모양).
    static func dayString(_ ms: Int64, cal: Calendar) -> String {
        let c = cal.dateComponents([.year, .month, .day], from: SleepAuto.date(ms))
        return String(format: "%04d-%02d-%02d", c.year!, c.month!, c.day!)
    }

    /// 서버로 보내는 시각 문자열(UTC, 밀리초까지).
    static func isoString(_ ms: Int64) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        f.timeZone = TimeZone(identifier: "UTC")
        return f.string(from: SleepAuto.date(ms))
    }
}
