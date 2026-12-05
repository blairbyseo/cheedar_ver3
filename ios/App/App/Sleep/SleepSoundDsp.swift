import Foundation

/*
 * Portions adapted from DeltaSleep (https://github.com/ntufar/DeltaSleep):
 *   dsp/src/features.rs, dsp/src/apnea.rs (SyllabicTracker, RespEnvelope, NoiseFloor,
 *   PeriodicityTracker, BreathingMedianTracker, EventStateMachine), dsp/src/engine.rs,
 *   dsp/src/apnea_config.rs, dsp/src/phase_config.rs
 * MIT License · Copyright (c) 2026 Nicolai Tufar
 *
 * 안드로이드 SoundFeatures.java · SpeechDetector.java · BreathingTracker.java 를 그대로 옮겼다.
 * 계산 순서와 float/double 구분까지 맞춰 두 플랫폼이 같은 소리에 같은 숫자를 낸다.
 */

/// 0.01초 조각(16kHz 샘플 160개) → 소리 크기·날카로움·말소리 대역 비율.
/// 필터 상태가 조각 사이에 이어지므로 밤새 같은 객체를 써야 한다.
final class SoundFeatures {
    private static let fs: Float = 16_000
    private static let dt: Float = 1 / fs
    private static let rcSpeechLp = Float(1.0 / (2.0 * Double.pi * 3000.0))
    private static let rcSpeechHp = Float(1.0 / (2.0 * Double.pi * 300.0))
    private static let alphaSpeechLp: Float = dt / (rcSpeechLp + dt)
    private static let alphaSpeechHp: Float = rcSpeechHp / (rcSpeechHp + dt)

    private var lpPrevOut: Float = 0
    private var hpPrevIn: Float = 0
    private var hpPrevOut: Float = 0

    private(set) var rms: Float = 0
    private(set) var zcr: Float = 0
    private(set) var speechRatio: Float = 0
    private(set) var speechRms: Float = 0

    func compute(_ samples: UnsafeBufferPointer<Int16>) {
        let n = samples.count
        if n <= 0 {
            rms = 0; zcr = 0; speechRatio = 0; speechRms = 0
            return
        }
        var sumSq: Float = 0
        var speechSq: Float = 0
        var zeroCrossings = 0
        var prevSign = samples[0] >= 0
        let aLp = SoundFeatures.alphaSpeechLp
        let aHp = SoundFeatures.alphaSpeechHp

        for i in 0..<n {
            let x = Float(samples[i]) / 32_768
            sumSq += x * x

            let sign = x >= 0
            if sign != prevSign { zeroCrossings += 1 }
            prevSign = sign

            lpPrevOut = aLp * x + (1 - aLp) * lpPrevOut
            let hp = aHp * (hpPrevOut + lpPrevOut - hpPrevIn)
            hpPrevIn = lpPrevOut
            hpPrevOut = hp
            speechSq += hp * hp
        }

        let totalPower = sumSq / Float(n)
        let speechPower = speechSq / Float(n)
        rms = Float(Double(totalPower).squareRoot())
        zcr = Float(zeroCrossings) / Float(n)
        speechRatio = totalPower > 1e-10 ? speechPower / totalPower : 0
        speechRms = Float(Double(speechPower).squareRoot())
    }
}

/// 이 0.01초 조각이 TV·대화 같은 '말소리'인지 판단한다. 말소리 대역 비율과 음절 단위로
/// 크기가 오르내리는 정도가 둘 다 넘어야 말소리.
final class SpeechDetector {
    private static let ring = 100
    private static let downsample: Int64 = 5
    private static let update: Int64 = 100
    private static let speechRatioMin: Float = 0.35
    private static let syllabicIndexMin: Float = 0.30

    private var buf = [Float](repeating: 0, count: SpeechDetector.ring)
    private var head = 0
    private var filled = 0
    private var index: Float = 0

    func update(frameIdx: Int64, speechRatio: Float, speechRms: Float) -> Bool {
        if frameIdx % SpeechDetector.downsample == 0 {
            buf[head] = speechRms
            head = (head + 1) % SpeechDetector.ring
            filled = min(filled + 1, SpeechDetector.ring)
        }
        if frameIdx % SpeechDetector.update == 0 { recompute() }
        return speechRatio > SpeechDetector.speechRatioMin && index > SpeechDetector.syllabicIndexMin
    }

    private func recompute() {
        if filled < 2 {
            index = 0
            return
        }
        let r = SpeechDetector.ring
        let start = (head + r - filled) % r
        var mean: Float = 0
        var diffSum: Float = 0
        var prev = buf[start]
        for i in 0..<filled {
            let v = buf[(start + i) % r]
            mean += v
            if i > 0 { diffSum += abs(v - prev) }
            prev = v
        }
        mean /= Float(filled)
        index = mean > 1e-9 ? diffSum / Float(filled - 1) / mean : 0
    }
}

/// 숨소리 추적기 — 숨 리듬(호흡수), 숨 간격 불규칙도(렘 판정), 무호흡·저호흡 의심 사건.
/// 원본과 다른 점(안드로이드와 같음): 헐떡임(gasp) 판정은 옮기지 않았다.
final class BreathingTracker {
    // ── apnea_config.rs ──
    static let framesPerSecond = 100
    private static let sampleRate: Float = 16_000
    private static let respHpHz: Float = 100
    private static let respLpHz: Float = 2_000
    private static let respSmoothMs: Float = 300
    private static let noiseBucketFrames = 10
    private static let noiseFloorBuckets = 600
    private static let noiseFloorPercentile: Float = 0.10
    private static let noiseFloorDefaultDb: Float = -80
    private static let periodicityDownsampleHz: Float = 20
    private static let periodicityDownsampleFrames: Int64 = 5
    private static let periodicityRingSamples = 900
    private static let breathPeriodMinS: Float = 2
    private static let breathPeriodMaxS: Float = 8
    private static let periodicityConfidenceThreshold: Float = 0.30
    private static let periodicityTieEpsilon: Float = 0.05
    private static let periodicityUpdateFrames: Int64 = 100
    private static let periodicityMinSamples = 200
    private static let breathingMedianFrames = 3_000
    private static let breathingMedianUpdateFrames: Int64 = 100
    private static let decrementFloorOffsetDb: Float = 3
    private static let decrementEntryReduction: Float = 0.30
    private static let decrementExitFraction: Float = 0.80
    private static let minEventDurationS: Float = 10
    private static let maxEventDurationS: Float = 120
    private static let hypopneaReductionLow: Float = 0.30
    private static let hypopneaReductionHigh: Float = 0.50
    private static let breathingConfirmS: Float = 2
    private static let gaspWindowAfterS: Float = 5

    // ── phase_config.rs ──
    private static let breathPeakProminence: Float = 1.15
    private static let breathTroughArm: Float = 0.80
    private static let breathPeakFloorMarginDb: Float = 6
    private static let breathPeakMinSepFrames: Int64 = 150
    private static let breathIntervalMaxFrames: Int64 = 1_000
    static let remBreathingFractionMin: Float = 0.5
    static let remMinBreathIntervals = 3

    // 사건 종류 — DeltaSleep EventType 순서
    static let eventApnea: Int64 = 0
    static let eventHypopnea: Int64 = 1

    // ── 숨소리 대역 필터 (고역 100Hz → 저역 2kHz) ──
    private static let dt: Float = 1 / sampleRate
    private static let rcHp = Float(1.0 / (2.0 * Double.pi * Double(respHpHz)))
    private static let rcLp = Float(1.0 / (2.0 * Double.pi * Double(respLpHz)))
    private static let alphaHp: Float = rcHp / (rcHp + dt)
    private static let alphaLp: Float = dt / (rcLp + dt)
    private static let envAlpha = Float(1.0 - exp(-(1000.0 / Double(framesPerSecond)) / Double(respSmoothMs)))

    private var hpPrevIn: Float = 0
    private var hpPrevOut: Float = 0
    private var lpPrevOut: Float = 0
    private var envelope: Float = 0

    // ── 잡음 바닥 (60초 동안 0.1초 최솟값들의 하위 10%) ──
    private var noiseBuckets = [Float](repeating: 0, count: BreathingTracker.noiseFloorBuckets)
    private var noiseHead = 0
    private var noiseFilled = 0
    private var bucketMin = Float.infinity
    private var framesInBucket = 0
    private var floorDb: Float = BreathingTracker.noiseFloorDefaultDb

    // ── 숨 리듬 (45초 자기상관) ──
    private var periodRing = [Float](repeating: 0, count: BreathingTracker.periodicityRingSamples)
    private var periodScratch = [Float](repeating: 0, count: BreathingTracker.periodicityRingSamples)
    private var corrAtLag = [Float](repeating: 0, count: Int(BreathingTracker.breathPeriodMaxS * BreathingTracker.periodicityDownsampleHz) + 1)
    private var periodHead = 0
    private var periodFilled = 0
    private(set) var breathingPresent = false
    private(set) var periodS: Float = 0
    private var periodConfidence: Float = 0

    // ── 30초 숨소리 중앙값 ──
    private var medianRing = [Float](repeating: 0, count: BreathingTracker.breathingMedianFrames)
    private var medianHead = 0
    private var medianFilled = 0
    private var medianLin: Float = 0

    // ── 숨 봉우리 검출 ──
    private var prevEnv: Float = 0
    private var rising = false
    private var peakMax: Float = 0
    private var framesSincePeak: Int64 = 0
    private var havePeak = false
    private var peakArmed = true

    // ── 사건 상태 기계 ──
    private enum State { case noSignal, breathing, decrement, afterEvent }
    private var state = State.noSignal
    private var breathingStreak: Int64 = 0
    private var decrementStart: Int64 = 0
    private var baselineLin: Float = 0
    private var minEnvLin: Float = 0
    private var afterEventDeadline: Int64 = 0

    /// 끝난 사건 (시작 조각 번호, 길이(조각 수), 종류).
    private var events: [(start: Int64, length: Int64, type: Int64)] = []

    // ── 30초 칸 누적 ──
    private var epochFrames = 0
    private var breathingFrames = 0
    private var periodSum: Double = 0
    private var periodCount = 0
    private var intervalSum: Double = 0
    private var intervalSqSum: Double = 0
    private var intervalCount = 0

    struct EpochBreath {
        /// 이 30초에 숨 리듬이 잡혔는지(절반 넘는 조각, 또는 숨 3번 이상).
        let breathingPresent: Bool
        /// 숨 쉬는 동안의 평균 숨 주기(초). 숨이 한 번도 안 잡혔으면 0.
        let breathPeriodS: Float
        /// 숨 간격 변동계수 — 클수록 불규칙. 간격이 2개 미만이면 0.
        let breathPeriodCv: Float
    }

    static func db(_ lin: Float) -> Float {
        Float(20.0 * log10(Double(lin) + 1e-6))
    }

    static func dbToLin(_ db: Float) -> Float {
        Float(pow(10.0, Double(db) / 20.0))
    }

    /// 조각 하나 처리. frameIdx 는 녹음 시작부터 센 조각 번호(0부터).
    func process(_ samples: UnsafeBufferPointer<Int16>, frameIdx: Int64) {
        let n = samples.count
        // 1. 숨소리 대역 크기 + 0.3초 평활
        var sumSq: Float = 0
        let aHp = BreathingTracker.alphaHp
        let aLp = BreathingTracker.alphaLp
        for i in 0..<n {
            let x = Float(samples[i]) / 32_768
            let hp = aHp * (hpPrevOut + x - hpPrevIn)
            hpPrevIn = x
            hpPrevOut = hp
            lpPrevOut = aLp * hp + (1 - aLp) * lpPrevOut
            sumSq += lpPrevOut * lpPrevOut
        }
        let frameRms: Float = n > 0 ? Float(Double(sumSq / Float(n)).squareRoot()) : 0
        envelope += BreathingTracker.envAlpha * (frameRms - envelope)
        let env = envelope

        // 2. 잡음 바닥
        updateNoiseFloor(BreathingTracker.db(frameRms))

        // 3. 숨 리듬 — 0.05초마다 모으고 1초마다 다시 계산
        if frameIdx % BreathingTracker.periodicityDownsampleFrames == 0 {
            periodRing[periodHead] = env
            periodHead = (periodHead + 1) % BreathingTracker.periodicityRingSamples
            periodFilled = min(periodFilled + 1, BreathingTracker.periodicityRingSamples)
        }
        if frameIdx % BreathingTracker.periodicityUpdateFrames == 0 { computePeriodicity() }

        // 4. 30초 중앙값 — 1초마다 다시 계산
        medianRing[medianHead] = env
        medianHead = (medianHead + 1) % BreathingTracker.breathingMedianFrames
        medianFilled = min(medianFilled + 1, BreathingTracker.breathingMedianFrames)
        if frameIdx % BreathingTracker.breathingMedianUpdateFrames == 0 { recomputeMedian() }
        let medianDb = BreathingTracker.db(medianLin)

        // 4b. 숨 봉우리 → 숨 간격
        detectBreathPeak(env)

        // 7. 사건 상태 기계
        updateMachine(frameIdx: frameIdx, env: env, medianDb: medianDb)

        // 8. 30초 칸 누적
        epochFrames += 1
        if breathingPresent {
            breathingFrames += 1
            periodSum += Double(periodS)
            periodCount += 1
        }
    }

    /// 30초 칸 마무리 — 숨 결과를 돌려주고 누적을 비운다.
    func takeEpoch() -> EpochBreath {
        let fraction: Float = epochFrames > 0 ? Float(breathingFrames) / Float(epochFrames) : 0
        var cv: Float = 0
        if intervalCount >= 2 {
            let mean = intervalSum / Double(intervalCount)
            let variance = max(0.0, intervalSqSum / Double(intervalCount) - mean * mean)
            cv = mean > 1e-6 ? Float(variance.squareRoot() / mean) : 0
        }
        let present = fraction > BreathingTracker.remBreathingFractionMin || intervalCount >= BreathingTracker.remMinBreathIntervals
        let period: Float = periodCount > 0 ? Float(periodSum / Double(periodCount)) : 0
        let out = EpochBreath(breathingPresent: present, breathPeriodS: period, breathPeriodCv: cv)

        epochFrames = 0
        breathingFrames = 0
        periodSum = 0
        periodCount = 0
        intervalSum = 0
        intervalSqSum = 0
        intervalCount = 0
        return out
    }

    /// 끝난 무호흡·저호흡 사건을 꺼낸다.
    func drainEvents() -> [(start: Int64, length: Int64, type: Int64)] {
        if events.isEmpty { return [] }
        let out = events
        events.removeAll()
        return out
    }

    // ───────── 내부 ─────────

    private func updateNoiseFloor(_ frameDb: Float) {
        bucketMin = min(bucketMin, frameDb)
        framesInBucket += 1
        if framesInBucket < BreathingTracker.noiseBucketFrames { return }
        noiseBuckets[noiseHead] = bucketMin
        noiseHead = (noiseHead + 1) % BreathingTracker.noiseFloorBuckets
        noiseFilled = min(noiseFilled + 1, BreathingTracker.noiseFloorBuckets)
        bucketMin = .infinity
        framesInBucket = 0
        let k = noiseFilled
        let sorted = noiseBuckets[0..<k].sorted()
        floorDb = sorted[min(Int(Float(k) * BreathingTracker.noiseFloorPercentile), k - 1)]
    }

    private func computePeriodicity() {
        let n = periodFilled
        if n < BreathingTracker.periodicityMinSamples {
            setPeriodicity(false, 0, 0)
            return
        }
        let cap = BreathingTracker.periodicityRingSamples
        let start = (periodHead + cap - n) % cap
        var mean: Float = 0
        for i in 0..<n {
            periodScratch[i] = periodRing[(start + i) % cap]
            mean += periodScratch[i]
        }
        mean /= Float(n)
        var r0: Float = 0
        for i in 0..<n {
            periodScratch[i] -= mean
            r0 += periodScratch[i] * periodScratch[i]
        }
        r0 /= Float(n)
        if r0 < 1e-16 {
            setPeriodicity(false, 0, 0)
            return
        }
        let lagMin = Int(BreathingTracker.breathPeriodMinS * BreathingTracker.periodicityDownsampleHz)
        let lagMax = Int(BreathingTracker.breathPeriodMaxS * BreathingTracker.periodicityDownsampleHz)
        var best = -Float.greatestFiniteMagnitude
        var lastLag = lagMin - 1
        var lag = lagMin
        while lag <= lagMax {
            if lag + BreathingTracker.periodicityMinSamples / 2 > n { break }
            let m = n - lag
            var r: Float = 0
            for i in 0..<m { r += periodScratch[i] * periodScratch[i + lag] }
            corrAtLag[lag] = (r / Float(m)) / r0
            best = max(best, corrAtLag[lag])
            lastLag = lag
            lag += 1
        }
        // 두 배 주기 오인 방지: 최대값에 가까운(0.05 이내) 가장 짧은 주기
        var bestLag = lagMin
        if lastLag >= lagMin {
            for l in lagMin...lastLag where corrAtLag[l] >= best - BreathingTracker.periodicityTieEpsilon {
                bestLag = l
                break
            }
        }
        let confidence = max(0, min(1, best))
        setPeriodicity(confidence > BreathingTracker.periodicityConfidenceThreshold,
                       Float(bestLag) / BreathingTracker.periodicityDownsampleHz, confidence)
    }

    private func setPeriodicity(_ present: Bool, _ period: Float, _ confidence: Float) {
        breathingPresent = present
        periodS = period
        periodConfidence = confidence
    }

    private func recomputeMedian() {
        let n = medianFilled
        if n == 0 {
            medianLin = 0
            return
        }
        let sorted = medianRing[0..<n].sorted()
        medianLin = sorted[n / 2]
    }

    private func detectBreathPeak(_ env: Float) {
        framesSincePeak += 1
        if env < BreathingTracker.breathTroughArm * medianLin { peakArmed = true }
        if env > prevEnv {
            if !rising {
                rising = true
                peakMax = env
            } else if env > peakMax {
                peakMax = env
            }
        } else if env < prevEnv && rising {
            rising = false
            if !havePeak {
                havePeak = true // 첫 봉우리는 시계만 맞춘다
                framesSincePeak = 0
            } else if peakArmed
                && framesSincePeak >= BreathingTracker.breathPeakMinSepFrames
                && peakMax > BreathingTracker.breathPeakProminence * medianLin
                && BreathingTracker.db(peakMax) > floorDb + BreathingTracker.breathPeakFloorMarginDb {
                if framesSincePeak <= BreathingTracker.breathIntervalMaxFrames {
                    let intervalS = Float(framesSincePeak) / Float(BreathingTracker.framesPerSecond)
                    intervalSum += Double(intervalS)
                    intervalSqSum += Double(intervalS * intervalS)
                    intervalCount += 1
                }
                framesSincePeak = 0
                peakArmed = false
            }
        }
        prevEnv = env
    }

    private func updateMachine(frameIdx: Int64, env: Float, medianDb: Float) {
        let fps = Float(BreathingTracker.framesPerSecond)
        switch state {
        case .noSignal:
            breathingStreak = breathingPresent ? breathingStreak + 1 : 0
            if breathingStreak >= Int64(BreathingTracker.breathingConfirmS * fps) { state = .breathing }
        case .breathing:
            // 숨소리 기준이 방 잡음과 구분 안 되면 판단하지 않는다
            if medianDb <= floorDb + BreathingTracker.decrementFloorOffsetDb { break }
            let entry = max(BreathingTracker.dbToLin(floorDb + BreathingTracker.decrementFloorOffsetDb),
                            (1 - BreathingTracker.decrementEntryReduction) * medianLin)
            if env < entry {
                state = .decrement
                decrementStart = frameIdx
                baselineLin = medianLin
                minEnvLin = env
            }
        case .decrement:
            minEnvLin = min(minEnvLin, env)
            let duration = frameIdx - decrementStart
            if duration > Int64(BreathingTracker.maxEventDurationS * fps) {
                // 2분 넘게 조용함 — 숨이 멈춘 게 아니라 소리를 놓친 것
                state = .noSignal
                breathingStreak = 0
                break
            }
            if env > BreathingTracker.decrementExitFraction * baselineLin {
                if duration >= Int64(BreathingTracker.minEventDurationS * fps) {
                    let reduction = max(0, min(1, 1 - minEnvLin / max(baselineLin, 1e-9)))
                    if reduction >= BreathingTracker.hypopneaReductionLow {
                        let type = reduction > BreathingTracker.hypopneaReductionHigh ? BreathingTracker.eventApnea : BreathingTracker.eventHypopnea
                        events.append((decrementStart, duration, type))
                        afterEventDeadline = frameIdx + Int64(BreathingTracker.gaspWindowAfterS * fps)
                        state = .afterEvent
                        break
                    }
                }
                state = .breathing // 너무 짧거나 얕음
            }
        case .afterEvent:
            if frameIdx >= afterEventDeadline { state = .breathing }
        }
    }
}
