import Foundation

/// 측정 기록 보관함 — 안드로이드 SleepSessionStore.java 와 같은 동작.
///
/// - 진행 상태: UserDefaults (측정 중인 세션 id·시작 시각·칸 수, 자동 기록 켜짐, 마지막 정상 종료 시각)
/// - 30초 판정 기록: Application Support/sleep/<sessionId>.log — 한 줄씩 덧붙인다(같은 줄 형식:
///   판정 줄, 사건 줄 "E,…", 센서 줄 "S,…"). 앱이 갑자기 꺼져도 그때까지의 기록은 남는다. 소리는 들어 있지 않다.
/// - 측정이 끝나면 바로 요약(NightSummary)을 만들어 '보낼 결과' 목록에 넣고 기록 파일은 지운다.
///   서버에 보내고 나면 markUploaded 로 목록에서 뺀다.
///
/// 녹음 큐와 플러그인 호출이 함께 부르므로 모든 공개 메서드는 잠금 안에서 돈다.
final class SleepSessionStore {
    static let shared = SleepSessionStore()

    private static let kSession = "cheddar.sleep.session_id"
    private static let kStarted = "cheddar.sleep.started_at"
    private static let kEpochs = "cheddar.sleep.epoch_count"
    private static let kPending = "cheddar.sleep.pending"
    private static let kAuto = "cheddar.sleep.auto_enabled"
    private static let kLastFinished = "cheddar.sleep.last_finished_at"
    private static let kLastEmpty = "cheddar.sleep.last_empty_at"
    private static let maxPending = 14

    private let prefs = UserDefaults.standard
    private let lock = NSRecursiveLock()

    /// 측정이 끝났을 때(정상·끊김 모두) 알림. result 는 잔 시간이 모자라면 nil.
    var onFinished: ((NightSummary.Result?, Bool) -> Void)?

    private init() {}

    private func locked<T>(_ body: () -> T) -> T {
        lock.lock(); defer { lock.unlock() }
        return body()
    }

    // ───────── 진행 상태 ─────────

    var isActive: Bool { locked { prefs.string(forKey: Self.kSession) != nil } }
    var sessionId: String? { locked { prefs.string(forKey: Self.kSession) } }
    var startedAt: Int64 { locked { Int64(prefs.double(forKey: Self.kStarted)) } }
    var epochCount: Int { locked { prefs.integer(forKey: Self.kEpochs) } }

    /// 새 측정 시작. 이미 측정 중이면 그 세션 id 를 그대로 돌려준다.
    @discardableResult
    func beginSession(_ nowMs: Int64) -> String {
        locked {
            if let current = prefs.string(forKey: Self.kSession) { return current }
            let id = "s\(nowMs)"
            try? FileManager.default.createDirectory(at: dir(), withIntermediateDirectories: true)
            prefs.set(id, forKey: Self.kSession)
            prefs.set(Double(nowMs), forKey: Self.kStarted)
            prefs.set(0, forKey: Self.kEpochs)
            return id
        }
    }

    /// 30초 판정 한 줄 저장.
    func appendEpoch(_ e: SleepEpoch) {
        locked {
            guard let id = prefs.string(forKey: Self.kSession) else { return }
            // 시작보다 먼저 시작된 30초 칸은 버린다(안드로이드와 같은 규칙)
            let epochStart = e.endMs - Int64(NightSummary.epochSeconds) * 1000
            if epochStart < Int64(prefs.double(forKey: Self.kStarted)) - 1000 { return }
            guard append(e.toLine(), to: id) else { return }
            prefs.set(prefs.integer(forKey: Self.kEpochs) + 1, forKey: Self.kEpochs)
        }
    }

    /// 무호흡(0)·저호흡(1) 의심 사건 한 줄 저장. 측정 중이 아니거나 시작 전 사건이면 버린다.
    func appendEvent(midMs: Int64, type: Int64, durationMs: Int64) {
        locked {
            guard let id = prefs.string(forKey: Self.kSession), midMs >= Int64(prefs.double(forKey: Self.kStarted)) else { return }
            _ = append("E,\(midMs),\(type),\(durationMs)", to: id)
        }
    }

    /// 30초 칸의 움직임 센서 값 한 줄 저장(기록 전용). 값이 하나도 없으면 적지 않는다.
    func appendSensor(epochEndMs: Int64, reading: SensorEpoch.Reading?) {
        locked {
            guard let id = prefs.string(forKey: Self.kSession), let reading = reading, !reading.isEmpty else { return }
            _ = append(reading.toLine(epochEndMs), to: id)
        }
    }

    /// 측정 끝. 기록으로 요약을 만들어 '보낼 결과'에 넣고, 기록 파일을 지우고, 진행 상태를 비운다.
    /// normal=false 는 끊김(마이크 문제·앱 종료)으로 끝난 경우 — 같은 밤에 다시 잴 수 있게 둔다.
    @discardableResult
    func finishSession(normal: Bool) -> NightSummary.Result? {
        let result: NightSummary.Result? = locked {
            guard let id = prefs.string(forKey: Self.kSession) else { return nil }
            let file = logFile(id)
            let lines = readLines(file)
            let epochs = lines.compactMap(SleepEpoch.fromLine)
            let events: [(midMs: Int64, type: Int64)] = lines.compactMap { line in
                guard line.hasPrefix("E,") else { return nil }
                let p = line.split(separator: ",")
                guard p.count == 4, let mid = Int64(p[1]), let type = Int64(p[2]) else { return nil }
                return (mid, type)
            }
            var readings: [Int64: SensorEpoch.Reading] = [:]
            for line in lines { if let (k, v) = SensorEpoch.Reading.fromLine(line) { readings[k] = v } }

            let r = NightSummary.compute(sessionId: id, epochs: epochs, events: events, interrupted: !normal)
            if let r = r {
                addPending(r, series: SensorEpoch.series(epochs, readings))
                prefs.removeObject(forKey: Self.kLastEmpty)
            } else {
                // 잰 시간이 짧거나 잠든 구간을 못 찾아 결과가 없다 — 홈 카드가 이유를 한 줄로 알린다
                prefs.set(Double(SleepAuto.ms(Date())), forKey: Self.kLastEmpty)
            }
            try? FileManager.default.removeItem(at: file)
            prefs.removeObject(forKey: Self.kSession)
            prefs.removeObject(forKey: Self.kStarted)
            prefs.removeObject(forKey: Self.kEpochs)
            if normal { prefs.set(Double(SleepAuto.ms(Date())), forKey: Self.kLastFinished) }
            return r
        }
        onFinished?(result, normal)
        return result
    }

    // ───────── 자동 기록 설정 ─────────

    /// 마지막으로 측정이 정상으로 끝난 시각. 같은 밤에 다시 시작하지 않는 데 쓴다.
    var lastFinishedAt: Int64 { locked { Int64(prefs.double(forKey: Self.kLastFinished)) } }

    /// 마지막으로 결과 없이 끝난 측정의 시각(없으면 0). 결과가 나오면 지운다.
    var lastEmptyAt: Int64 { locked { Int64(prefs.double(forKey: Self.kLastEmpty)) } }

    var isAutoEnabled: Bool {
        get { locked { prefs.bool(forKey: Self.kAuto) } }
        set { locked { prefs.set(newValue, forKey: Self.kAuto) } }
    }

    /// 측정 중으로 적혀 있는데 녹음기가 안 돌고 있으면(밤중에 앱이 꺼짐) 끊김으로 마무리한다 — 안드로이드와 같은 규칙.
    func recoverIfStale(recorderArmed: Bool) {
        guard isActive, !recorderArmed else { return }
        let now = SleepAuto.ms(Date())
        let started = startedAt
        if now - started <= 15_000 { return }
        if !SleepAuto.shouldFinishStale(sessionStartMs: started, nowMs: now, autoEnabled: isAutoEnabled) { return }
        finishSession(normal: false)
    }

    // ───────── 보낼 결과 ─────────

    func pendingNights() -> [[String: Any]] {
        locked {
            guard let data = prefs.data(forKey: Self.kPending),
                  let arr = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] else { return [] }
            return arr
        }
    }

    func markUploaded(_ sessionIds: Set<String>) {
        locked {
            let kept = pendingNights().filter { !sessionIds.contains(($0["sessionId"] as? String) ?? "") }
            savePending(kept)
        }
    }

    static func toJson(_ r: NightSummary.Result) -> [String: Any] {
        var o: [String: Any] = [
            "sessionId": r.sessionId,
            "day": r.day,
            "asleep_minutes": r.asleepMinutes,
            "bed_start": NightSummary.isoString(r.bedStartMs),
            "wake_end": NightSummary.isoString(r.wakeEndMs),
            "interrupted": r.interrupted,
            "epochs": r.epochCount,
            "deep_minutes": r.deepMinutes,
            "light_minutes": r.lightMinutes,
            "rem_minutes": r.remMinutes,
            "awake_minutes": r.awakeMinutes,
            "awakenings": r.awakenings,
            "sleep_efficiency": r.sleepEfficiency,
            "breathing_detected_pct": r.breathingDetectedPct,
            "apnea_count": r.apneaCount,
            "hypopnea_count": r.hypopneaCount,
        ]
        // 15.6f 가 15.600000381… 로 가지 않도록 소수 한 자리 문자열을 거쳐 Double 로
        o["breathing_rate"] = r.breathingRate.map { Double(String(describing: $0)) ?? Double($0) } ?? NSNull()
        return o
    }

    private func addPending(_ r: NightSummary.Result, series: [String: Any]?) {
        var all = pendingNights()
        var night = Self.toJson(r)
        if let series = series { night["sensor_series"] = series }
        all.append(night)
        // 오래 못 보낸 결과가 끝없이 쌓이지 않게 최근 것만 남긴다
        while all.count > Self.maxPending { all.removeFirst() }
        savePending(all)
    }

    private func savePending(_ arr: [[String: Any]]) {
        if let data = try? JSONSerialization.data(withJSONObject: arr) { prefs.set(data, forKey: Self.kPending) }
    }

    // ───────── 파일 ─────────

    private func dir() -> URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return base.appendingPathComponent("sleep", isDirectory: true)
    }

    private func logFile(_ sessionId: String) -> URL {
        dir().appendingPathComponent("\(sessionId).log")
    }

    /// 한 줄 덧붙이기. 잠금 중에도 쓸 수 있게 파일 보호를 '처음 잠금 해제 후'로 둔다
    /// (기본값 '완전 보호'면 잠긴 동안 쓰기가 실패한다 — 수면 측정은 잠긴 동안 쓴다).
    private func append(_ line: String, to sessionId: String) -> Bool {
        let url = logFile(sessionId)
        let fm = FileManager.default
        do {
            if !fm.fileExists(atPath: url.path) {
                try fm.createDirectory(at: dir(), withIntermediateDirectories: true,
                                       attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
                guard fm.createFile(atPath: url.path, contents: nil,
                                    attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication]) else { return false }
            }
            let h = try FileHandle(forWritingTo: url)
            defer { try? h.close() }
            try h.seekToEnd()
            try h.write(contentsOf: Data((line + "\n").utf8))
            return true
        } catch {
            NSLog("[SleepSessionStore] 기록 저장 실패: \(error)")
            return false
        }
    }

    private func readLines(_ url: URL) -> [String] {
        guard let text = try? String(contentsOf: url, encoding: .utf8) else { return [] }
        return text.split(separator: "\n").map(String.init)
    }
}
