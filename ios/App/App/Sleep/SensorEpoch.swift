import Foundation

/// 30초 한 칸 동안의 밝기·움직임 메모장 — 안드로이드 SensorEpoch.java 와 같은 값·같은 단위.
///
/// **기록만 한다 — 수면 판정에는 쓰지 않는다.**
/// 아이폰은 앱이 조도센서 값을 읽을 수 없어 밝기(lux)는 항상 nil 이다(안드로이드에서 센서가 없는 폰과 같은 모양).
/// 움직임·자세는 가속도센서(CoreMotion)로 같은 단위(mm/s², 중력 대비 %)로 맞춘다.
/// 센서 큐(onAccel)와 녹음 큐(take)가 함께 부르므로 잠금으로 보호한다.
final class SensorEpoch {
    static let gravity: Float = 9.80665
    private static let maxLux = 100_000
    private static let maxMove = 100_000

    /// 한 칸의 값. 센서가 없거나 값이 안 들어온 항목은 nil.
    struct Reading {
        let lux: Int?
        let move: Int?
        let peak: Int?
        let face: Int?

        var isEmpty: Bool { lux == nil && move == nil && peak == nil && face == nil }

        /// 기록 파일 한 줄: "S,칸끝시각ms,밝기,움직임,최대움직임,자세" — 없는 값은 x.
        func toLine(_ endMs: Int64) -> String {
            "S,\(endMs),\(Reading.str(lux)),\(Reading.str(move)),\(Reading.str(peak)),\(Reading.str(face))"
        }

        static func fromLine(_ line: String) -> (Int64, Reading)? {
            guard line.hasPrefix("S,") else { return nil }
            let p = line.trimmingCharacters(in: .whitespacesAndNewlines).split(separator: ",", omittingEmptySubsequences: false).map(String.init)
            guard p.count == 6, let end = Int64(p[1]) else { return nil }
            func num(_ s: String) -> Int?? { s == "x" ? .some(nil) : Int(s).map { .some($0) } }
            guard let lux = num(p[2]), let move = num(p[3]), let peak = num(p[4]), let face = num(p[5]) else { return nil }
            return (end, Reading(lux: lux, move: move, peak: peak, face: face))
        }

        private static func str(_ v: Int?) -> String { v.map(String.init) ?? "x" }
    }

    private let lock = NSLock()

    private var luxSum: Double = 0
    private var luxCount = 0
    private var lastLux = Float.nan

    private var hasPrev = false
    private var px: Float = 0, py: Float = 0, pz: Float = 0
    private var deltaSqSum: Double = 0
    private var deltaMax: Float = 0
    private var deltaCount = 0
    private var zSum: Double = 0
    private var zCount = 0

    func onLight(_ lux: Float) {
        lock.lock(); defer { lock.unlock() }
        if lux.isNaN || lux < 0 { return }
        lastLux = lux
        luxSum += Double(lux)
        luxCount += 1
    }

    /// 안드로이드 가속도센서와 같은 방향·단위(m/s², 화면이 위면 z = +9.8)로 넣는다.
    func onAccel(_ x: Float, _ y: Float, _ z: Float) {
        lock.lock(); defer { lock.unlock() }
        if hasPrev {
            let dx = x - px, dy = y - py, dz = z - pz
            let d = Float(Double(dx * dx + dy * dy + dz * dz).squareRoot())
            deltaSqSum += Double(d) * Double(d)
            if d > deltaMax { deltaMax = d }
            deltaCount += 1
        }
        px = x; py = y; pz = z
        hasPrev = true
        zSum += Double(z)
        zCount += 1
    }

    /// 지금까지 모은 한 칸을 꺼내고 다음 칸을 위해 비운다.
    func take() -> Reading {
        lock.lock(); defer { lock.unlock() }
        return takeLocked()
    }

    private func takeLocked() -> Reading {
        var lux: Int?
        if luxCount > 0 { lux = SensorEpoch.clamp(javaRound(luxSum / Double(luxCount)), 0, SensorEpoch.maxLux) }
        else if !lastLux.isNaN { lux = SensorEpoch.clamp(Int64(javaRound(lastLux)), 0, SensorEpoch.maxLux) }

        var move: Int?, peak: Int?, face: Int?
        if deltaCount > 0 {
            move = SensorEpoch.clamp(javaRound((deltaSqSum / Double(deltaCount)).squareRoot() * 1000.0), 0, SensorEpoch.maxMove)
            peak = SensorEpoch.clamp(javaRound(Double(deltaMax) * 1000.0), 0, SensorEpoch.maxMove)
        }
        if zCount > 0 { face = SensorEpoch.clamp(javaRound(zSum / Double(zCount) / Double(SensorEpoch.gravity) * 100.0), -100, 100) }

        luxSum = 0; luxCount = 0
        deltaSqSum = 0; deltaMax = 0; deltaCount = 0
        zSum = 0; zCount = 0
        return Reading(lux: lux, move: move, peak: peak, face: face)
    }

    /// 측정을 새로 시작할 때 — 멈춰 있던 동안의 값이 다음 칸에 섞이지 않게 모두 비운다.
    func reset() {
        lock.lock(); defer { lock.unlock() }
        _ = takeLocked()
        lastLux = .nan
        hasPrev = false
    }

    static func clamp(_ v: Int64, _ lo: Int, _ hi: Int) -> Int {
        Int(max(Int64(lo), min(Int64(hi), v)))
    }

    // ───────── 하룻밤 묶음 ─────────

    static let seriesVersion = 2
    static let maxSeriesEpochs = 2_000

    /// 하룻밤의 30초 칸과 센서 값을 서버로 보낼 묶음으로 만든다(안드로이드 seriesJson 과 같은 키·단위).
    /// 소리는 들어 있지 않다. 칸이 없거나 너무 많으면 nil.
    static func series(_ epochs: [SleepEpoch], _ readings: [Int64: Reading]) -> [String: Any]? {
        let n = epochs.count
        if n == 0 || n > maxSeriesEpochs { return nil }
        let start = epochs[0].endMs
        var t: [Any] = [], phase: [Any] = [], lux: [Any] = [], move: [Any] = [], peak: [Any] = [], face: [Any] = []
        var rms: [Any] = [], rmsSd: [Any] = [], speech: [Any] = [], breathMs: [Any] = [], breathCv: [Any] = []
        let null = NSNull()
        for e in epochs {
            let r = readings[e.endMs]
            let fill = e.isScreenOnFill
            let breath = !fill && e.breathPeriodS > 0
            t.append(Int(javaRound(Double(e.endMs - start) / 1000.0)))
            phase.append(fill ? -1 : e.phase)
            lux.append(r?.lux ?? null)
            move.append(r?.move ?? null)
            peak.append(r?.peak ?? null)
            face.append(r?.face ?? null)
            rms.append(fill ? null : clamp(javaRound(Double(e.meanRms) * 1e6), 0, 1_000_000) as Any)
            rmsSd.append(fill ? null : clamp(javaRound(Double(max(0, e.rmsVariance)).squareRoot() * 1e6), 0, 1_000_000) as Any)
            speech.append(fill ? null : clamp(javaRound(Double(e.externalAudioFraction) * 1000.0), 0, 1000) as Any)
            breathMs.append(breath ? clamp(javaRound(Double(e.breathPeriodS) * 1000.0), 0, 20_000) as Any : null)
            breathCv.append(breath ? clamp(javaRound(Double(e.breathPeriodCv) * 1000.0), 0, 10_000) as Any : null)
        }
        return ["v": seriesVersion, "start_ms": start, "t": t, "phase": phase, "lux": lux, "move": move, "peak": peak,
                "face": face, "rms": rms, "rms_sd": rmsSd, "speech": speech, "breath_ms": breathMs, "breath_cv": breathCv]
    }
}
