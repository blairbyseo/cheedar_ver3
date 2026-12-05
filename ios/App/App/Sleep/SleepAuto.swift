import Foundation

/// '매일 밤 수면 측정'의 시간 규칙 — 안드로이드 SleepAuto.java 와 같은 값.
///
/// - 밤 구간: 밤 9시 ~ 다음 날 오전 9시. 이 안에서 '휴대폰이 잠겨 있을 때만' 소리를 분석한다.
/// - 측정 시작: 밤 구간에서 처음 잠겼을 때. 같은 밤에 이미 끝난 측정이 있으면 다시 시작하지 않는다.
/// - 측정 끝(둘 중 먼저):
///   1) 3시간 넘게 잰 뒤, 오전 5시~오전 9시 사이에 처음 잠금을 풀었을 때
///   2) 오전 9시
///
/// 아이폰만 다른 점: 앱이 백그라운드에 있으면 마이크를 새로 켤 수 없어서, 사용자가 밤에 한 번
/// '측정 시작'(홈 카드 버튼 또는 밤 9시 알림)을 눌러 마이크를 미리 켜 둔다(SleepRecorder).
enum SleepAuto {
    static let nightStartMinute = 21 * 60
    static let nightLengthMs: Int64 = 12 * 60 * 60 * 1000
    static let minRecordMs: Int64 = 3 * 60 * 60 * 1000
    static let wakeFromHour = 5
    static let hardEndHour = 9
    static let epochMs: Int64 = 30_000
    static let minAwakeFill = 3
    static let maxAwakeFill = 16 * 120

    static var calendar: Calendar {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone.current
        return c
    }

    static func date(_ ms: Int64) -> Date { Date(timeIntervalSince1970: TimeInterval(ms) / 1000) }
    static func ms(_ d: Date) -> Int64 { Int64((d.timeIntervalSince1970 * 1000).rounded()) }

    /// now 직전(또는 같은)의 밤 시작(밤 9시).
    static func nightStartMs(_ nowMs: Int64, cal: Calendar = calendar) -> Int64 {
        let today = cal.startOfDay(for: date(nowMs)).addingTimeInterval(TimeInterval(nightStartMinute * 60))
        if ms(today) <= nowMs { return ms(today) }
        return ms(cal.date(byAdding: .day, value: -1, to: today)!)
    }

    /// 다음 밤 시작.
    static func nextNightStartMs(_ nowMs: Int64, cal: Calendar = calendar) -> Int64 {
        ms(cal.date(byAdding: .day, value: 1, to: date(nightStartMs(nowMs, cal: cal)))!)
    }

    /// 지금이 밤 구간(밤 9시 ~ 오전 9시)인지.
    static func inNight(_ nowMs: Int64, cal: Calendar = calendar) -> Bool {
        nowMs - nightStartMs(nowMs, cal: cal) < nightLengthMs
    }

    /// 잠긴 지금 새 측정을 시작할지 — 밤 구간이고, 이번 밤에 끝난 측정이 아직 없을 때.
    static func shouldStartSession(_ nowMs: Int64, lastFinishedMs: Int64, cal: Calendar = calendar) -> Bool {
        inNight(nowMs, cal: cal) && lastFinishedMs < nightStartMs(nowMs, cal: cal)
    }

    /// 녹음기 없이 '측정 중'으로 남은 기록을 끊김으로 마감할지 — 안드로이드와 같은 규칙.
    static func shouldFinishStale(sessionStartMs: Int64, nowMs: Int64, autoEnabled: Bool, cal: Calendar = calendar) -> Bool {
        !autoEnabled || pastHardEnd(sessionStartMs: sessionStartMs, nowMs: nowMs, cal: cal)
    }

    /// 측정 시작 후 처음 오는 오전 9시 — 늦어도 이때는 끝낸다.
    static func hardEndMs(_ sessionStartMs: Int64, cal: Calendar = calendar) -> Int64 {
        let start = date(sessionStartMs)
        var end = cal.startOfDay(for: start).addingTimeInterval(TimeInterval(hardEndHour * 3600))
        if !(end > start) { end = cal.date(byAdding: .day, value: 1, to: end)! }
        return ms(end)
    }

    static func pastHardEnd(sessionStartMs: Int64, nowMs: Int64, cal: Calendar = calendar) -> Bool {
        nowMs >= hardEndMs(sessionStartMs, cal: cal)
    }

    /// 잠금 해제 순간에 측정을 끝낼지.
    static func shouldEndOnUnlock(sessionStartMs: Int64, nowMs: Int64, cal: Calendar = calendar) -> Bool {
        if pastHardEnd(sessionStartMs: sessionStartMs, nowMs: nowMs, cal: cal) { return true }
        if nowMs - sessionStartMs < minRecordMs { return false }
        let hour = cal.component(.hour, from: date(nowMs))
        return hour >= wakeFromHour && hour < hardEndHour
    }

    /// 잠금이 풀려 분석을 멈췄던 구간을 '깸' 칸으로 채운다. 짧게 풀었어도 최소 3칸.
    static func awakeFill(pausedAtMs: Int64, resumedAtMs: Int64) -> [SleepEpoch] {
        let gap = max(0, resumedAtMs - pausedAtMs)
        let n = Int(max(Int64(minAwakeFill), min(Int64(maxAwakeFill), javaRound(Double(gap) / Double(epochMs)))))
        let step = max(1, gap / Int64(n))
        return (1...n).map { i in
            SleepEpoch(endMs: pausedAtMs + step * Int64(i), phase: SleepEpoch.awake, meanRms: 0, rmsVariance: 0, externalAudioFraction: 0)
        }
    }
}
