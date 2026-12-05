import Foundation

/*
 * Portions adapted from DeltaSleep (https://github.com/ntufar/DeltaSleep),
 * dsp/src/classifier.rs, dsp/src/phase_config.rs
 * MIT License · Copyright (c) 2026 Nicolai Tufar
 *
 * 안드로이드 android/app/src/main/java/com/cheddar/care/sleep/Epoch.java · EpochClassifier.java 를
 * 그대로 옮겼다. 판정이 두 플랫폼에서 같아야 하므로 숫자·순서를 바꾸지 않는다.
 */

/// 30초 한 칸의 판정 기록. 소리 자체는 들어 있지 않다 — 숫자 요약과 판정만.
/// 기록 파일 한 줄: "끝난시각ms,판정,평균크기,크기분산,말소리비율,숨주기초,숨간격변동"
struct SleepEpoch {
    // 순서 값이 곧 다듬기(중앙값)에 쓰인다 — DeltaSleep SleepPhase 와 같은 순서
    static let awake = 0
    static let light = 1
    static let deep = 2
    /// 렘(추정) — 검증 안 된 후보 규칙.
    static let rem = 3

    let endMs: Int64
    let phase: Int
    let meanRms: Float
    let rmsVariance: Float
    /// 30초 중 TV·대화처럼 말소리로 판단된 0.01초 조각의 비율 (0~1).
    let externalAudioFraction: Float
    /// 숨 쉬는 동안의 평균 숨 주기(초). 숨이 안 잡혔으면 0. 호흡수 = 60 / 이 값.
    let breathPeriodS: Float
    /// 숨 간격 변동계수 — 클수록 숨이 불규칙. 간격이 2개 미만이면 0.
    let breathPeriodCv: Float

    init(endMs: Int64, phase: Int, meanRms: Float, rmsVariance: Float, externalAudioFraction: Float,
         breathPeriodS: Float = 0, breathPeriodCv: Float = 0) {
        self.endMs = endMs
        self.phase = phase
        self.meanRms = meanRms
        self.rmsVariance = rmsVariance
        self.externalAudioFraction = externalAudioFraction
        self.breathPeriodS = breathPeriodS
        self.breathPeriodCv = breathPeriodCv
    }

    /// 마이크로 잰 칸이 아니라 '화면이 켜져 있던 시간'을 채운 칸인지(SleepAuto.awakeFill — 크기 0의 깸).
    var isScreenOnFill: Bool {
        phase == SleepEpoch.awake && meanRms == 0
    }

    func toLine() -> String {
        "\(endMs),\(phase),\(meanRms),\(rmsVariance),\(externalAudioFraction),\(breathPeriodS),\(breathPeriodCv)"
    }

    /// 파일 한 줄 → 칸. 깨진 줄(앱이 쓰다 꺼진 마지막 줄 등)·사건 줄("E,…")·센서 줄("S,…")은 nil.
    static func fromLine(_ line: String) -> SleepEpoch? {
        if line.hasPrefix("E,") || line.hasPrefix("S,") { return nil }
        let p = line.trimmingCharacters(in: .whitespacesAndNewlines).split(separator: ",", omittingEmptySubsequences: false)
        if p.count < 5 || p.count > 7 { return nil }
        guard let end = Int64(p[0]), let phase = Int(p[1]), phase >= awake, phase <= rem,
              let rms = Float(p[2]), let variance = Float(p[3]), let ext = Float(p[4]) else { return nil }
        var period: Float = 0
        var cv: Float = 0
        if p.count >= 6 {
            guard let v = Float(p[5]) else { return nil }
            period = v
        }
        if p.count >= 7 {
            guard let v = Float(p[6]) else { return nil }
            cv = v
        }
        return SleepEpoch(endMs: end, phase: phase, meanRms: rms, rmsVariance: variance,
                          externalAudioFraction: ext, breathPeriodS: period, breathPeriodCv: cv)
    }
}

/// 30초 요약 → 깸 / 얕은 잠 / 깊은 잠 / 렘(추정). 기준값은 DeltaSleep 원작자의 고정값 그대로
/// (컴퓨터로 만든 가짜 밤 소리로 맞춘 값, 실제 사람으로는 검증 안 됨).
enum EpochClassifier {
    static let awakeRms: Float = 0.04
    static let awakeVar: Float = 0.0010
    static let deepRms: Float = 0.005
    static let remMovementMax: Float = 0.5
    static let remBreathCvMin: Float = 0.25
    static let externalAudioMax: Float = 0.5

    static func classify(meanRms: Float, rmsVariance: Float, breathingPresent: Bool = false,
                         breathPeriodCv: Float = 0, externalAudioFraction: Float = 0) -> Int {
        if meanRms == 0 { return SleepEpoch.awake }
        if meanRms > awakeRms || rmsVariance > awakeVar { return SleepEpoch.awake }
        let movementScore = rmsVariance / awakeVar
        if breathingPresent
            && movementScore < remMovementMax
            && breathPeriodCv > remBreathCvMin
            && externalAudioFraction < externalAudioMax {
            return SleepEpoch.rem
        }
        if meanRms < deepRms { return SleepEpoch.deep }
        return SleepEpoch.light
    }
}

// ───────── 자바와 같은 반올림 ─────────
// 자바 Math.round 는 floor(x + 0.5) 다. Swift 의 .rounded() 는 0.5 에서 0 반대쪽으로 올려
// 음수에서 결과가 달라지므로 두 플랫폼 숫자를 맞추려고 따로 둔다.

@inline(__always) func javaRound(_ x: Float) -> Int {
    Int((x + 0.5).rounded(.down))
}

@inline(__always) func javaRound(_ x: Double) -> Int64 {
    Int64((x + 0.5).rounded(.down))
}
