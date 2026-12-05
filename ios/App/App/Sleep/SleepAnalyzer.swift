import Foundation

/*
 * Portions adapted from DeltaSleep (https://github.com/ntufar/DeltaSleep),
 * dsp/src/engine.rs (EpochAccumulator / compute_epoch)
 * MIT License · Copyright (c) 2026 Nicolai Tufar
 *
 * 안드로이드 SleepAnalyzer.java 를 그대로 옮겼다.
 */

/// 0.01초 조각을 받아 숫자로 바꾸고, 3,000개(30초)가 모이면 판정 한 칸을 돌려준다.
/// 녹음기가 밤새 같은 객체 하나에 계속 넣는다. 30초는 시계가 아니라 조각 수로 센다.
final class SleepAnalyzer {
    static let sampleRate = 16_000
    static let frameSamples = 160      // 0.01초
    static let framesPerEpoch = 3_000  // 30초
    private static let frameMs = Int64(1000 / BreathingTracker.framesPerSecond)

    private let features = SoundFeatures()
    private let speech = SpeechDetector()
    private let breathing = BreathingTracker()
    private var frameIdx: Int64 = 0

    // 30초 메모장 — 소리는 없고 숫자 합계만
    private var rmsSum: Double = 0
    private var rmsSqSum: Double = 0
    private var count = 0
    private var speechFrames = 0

    /// 끝난 사건 (가운데 시각ms, 종류(0 무호흡·1 저호흡), 길이ms).
    private var events: [(midMs: Int64, type: Int64, durationMs: Int64)] = []

    /// 조각 하나 처리. 30초가 찼으면 그 칸을, 아니면 nil. nowMs 는 칸의 끝 시각으로 쓰인다.
    func process(_ frame: UnsafeBufferPointer<Int16>, nowMs: Int64) -> SleepEpoch? {
        features.compute(frame)
        let isSpeech = speech.update(frameIdx: frameIdx, speechRatio: features.speechRatio, speechRms: features.speechRms)
        breathing.process(frame, frameIdx: frameIdx)

        // 사건은 '몇 번째 조각'으로 나오므로 지금 시각에서 거슬러 실제 시각으로 바꾼다
        for ev in breathing.drainEvents() {
            let midFrame = ev.start + ev.length / 2
            let midMs = nowMs - (frameIdx - midFrame) * SleepAnalyzer.frameMs
            events.append((midMs, ev.type, ev.length * SleepAnalyzer.frameMs))
        }
        frameIdx += 1

        rmsSum += Double(features.rms)
        rmsSqSum += Double(features.rms) * Double(features.rms)
        count += 1
        if isSpeech { speechFrames += 1 }

        if count < SleepAnalyzer.framesPerEpoch { return nil }

        let mean = rmsSum / Double(count)
        let meanRms = Float(mean)
        let variance = Float(max(0.0, rmsSqSum / Double(count) - mean * mean))
        let external = Float(speechFrames) / Float(count)
        let b = breathing.takeEpoch()
        let phase = EpochClassifier.classify(meanRms: meanRms, rmsVariance: variance, breathingPresent: b.breathingPresent,
                                             breathPeriodCv: b.breathPeriodCv, externalAudioFraction: external)
        let e = SleepEpoch(endMs: nowMs, phase: phase, meanRms: meanRms, rmsVariance: variance,
                           externalAudioFraction: external, breathPeriodS: b.breathPeriodS, breathPeriodCv: b.breathPeriodCv)

        rmsSum = 0
        rmsSqSum = 0
        count = 0
        speechFrames = 0
        return e
    }

    /// 끝난 무호흡·저호흡 의심 사건을 꺼낸다.
    func drainEvents() -> [(midMs: Int64, type: Int64, durationMs: Int64)] {
        if events.isEmpty { return [] }
        let out = events
        events.removeAll()
        return out
    }
}
