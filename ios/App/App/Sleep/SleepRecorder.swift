import AVFoundation
import CoreMotion
import LocalAuthentication
import UIKit
import UserNotifications

/// 아이폰 수면 측정기 — 안드로이드 SleepRecordService.java 와 같은 규칙으로 잰다.
///
/// 안드로이드와 다른 점은 하나뿐이다: iOS 는 앱이 백그라운드에 있을 때 마이크를 **새로** 켤 수 없다.
/// 그래서 사용자가 밤에 한 번 '측정 시작'(홈 카드 버튼, 또는 밤 9시 알림을 누름)을 하면 앱이 화면에 있는
/// 그 순간 마이크를 켜 두고(arm), 이후 규칙은 안드로이드와 같다.
///
/// - 폰이 잠김 → 그 밤의 측정을 시작하거나(첫 번째) 이어서 분석한다
/// - 잠금 해제 → 폰을 쓰는 중 = 깨어 있음. 분석을 멈추고 그 시간은 나중에 '깸' 칸으로 채운다
///   (iOS 는 백그라운드에서 마이크를 다시 켤 수 없으므로 마이크는 켜 둔 채 소리를 버린다)
/// - 아침 첫 잠금 해제(5시 이후·3시간 넘게 잰 뒤) 또는 오전 9시 → 그 밤 측정 끝, 마이크를 끈다
/// 읽은 소리는 0.01초 조각마다 숫자로 바뀌고 버려진다. 남는 건 30초 판정뿐.
///
/// 잠김 판단: 잠금 암호를 쓰는 폰은 '보호된 데이터를 쓸 수 없음'(= 잠김) 알림으로 안다.
/// 암호를 안 쓰는 폰은 그 알림이 오지 않아, 앱이 백그라운드로 간 때를 잠김으로 본다.
final class SleepRecorder {
    static let shared = SleepRecorder()

    private static let silentFrameLimit = 200 // 2초 연속 완전 무음이면 마이크를 쓸 수 없는 것
    private static let micFailedNotificationId = "cheddar.sleep.mic_failed"

    private enum StopReason { case end, micFailed }

    private let store = SleepSessionStore.shared
    /// 분석·저장은 이 줄에서만 한다(소리 조각 처리 순서 보장).
    private let queue = DispatchQueue(label: "cheddar.sleep.analysis", qos: .utility)

    // 상태 — 메인 스레드에서만 바꾼다
    private(set) var armed = false          // 오늘 밤 마이크가 켜져 있음(안드로이드 '서비스가 떠 있음')
    private(set) var recording = false      // 지금 소리를 분석하는 중
    private var sessionStartMs: Int64 = 0
    private var pausedAtMs: Int64 = 0       // 잠금이 풀려 멈춘 시각(0 = 멈춤 아님)
    private var hardEndTimer: DispatchSourceTimer?
    private var observers: [NSObjectProtocol] = []

    // 오디오
    private var engine: AVAudioEngine?
    private var converter: AVAudioConverter?
    private let targetFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: Double(SleepAnalyzer.sampleRate),
                                             channels: 1, interleaved: true)!

    // 분석 줄(queue) 전용 상태
    private var analyzer: SleepAnalyzer?
    private var feeding = false
    private var frame = [Int16](repeating: 0, count: SleepAnalyzer.frameSamples)
    private var filled = 0
    private var silentFrames = 0

    // 움직임 센서(기록 전용)
    private let motion = CMMotionManager()
    private let sensorEpoch = SensorEpoch()
    private let sensorQueue = OperationQueue()

    private init() {
        sensorQueue.maxConcurrentOperationCount = 1
    }

    private func now() -> Int64 { SleepAuto.ms(Date()) }

    // ───────────────────────── 측정 준비(arm) ─────────────────────────

    enum ArmError: Error { case notNight, noPermission, audio(String) }

    /// 오늘 밤 측정을 준비한다 — 앱이 화면에 있을 때만 부른다(마이크를 새로 켤 수 있는 유일한 때).
    func arm() throws {
        dispatchPrecondition(condition: .onQueue(.main))
        if armed { return }
        let t = now()
        guard SleepAuto.inNight(t) else { throw ArmError.notNight }
        // 아이폰은 사람이 눌러야 시작되므로 '이번 밤에 이미 끝난 측정'이 있어도 다시 시작할 수 있다(2026-12-06).
        // 안드로이드의 '그 밤 끝' 표시(lastFinishedAt)는 자동 재시작을 막는 용도라 아이폰에서는 쓰지 않는다.
        guard Self.micGranted() else { throw ArmError.noPermission }

        try startEngine()
        armed = true
        NSLog("[SleepRecorder] 오늘 밤 측정 준비 — 잠금 암호 사용=\(Self.hasPasscode())")
        registerObservers()
        scheduleHardEnd(at: SleepAuto.hardEndMs(t))
        clearMicFailedNotification()

        // 앱이 꺼져 있던 사이 남은 측정이 있으면 이어서 쓴다. 지금은 잠금이 풀려 있으므로(앱을 쓰는 중)
        // '잠시 멈춤'으로 두고, 잠기면 그 사이를 '깸'으로 채운 뒤 이어 잰다 — 안드로이드 arm() 과 같음
        if store.isActive {
            sessionStartMs = store.startedAt
            if SleepAuto.shouldEndOnUnlock(sessionStartMs: sessionStartMs, nowMs: t) {
                endSession(normal: true)
                return
            }
            if pausedAtMs == 0 { pausedAtMs = t }
        }
        if isLockedNow() { onLocked() }
    }

    /// 오늘 측정을 끝낸다(사용자가 '측정 끝내기'를 누름). 재던 기록이 있으면 결과를 만든다.
    /// 같은 밤에 다시 [오늘 밤 측정 시작]을 누를 수 있다(실수로 끝낸 경우) — 새 측정으로 시작된다.
    func stopTonight() {
        dispatchPrecondition(condition: .onQueue(.main))
        if store.isActive { endSession(normal: true) } else { disarm() }
    }

    // ───────────────────────── 잠김/잠금 해제 ─────────────────────────

    private func registerObservers() {
        guard observers.isEmpty else { return }
        let nc = NotificationCenter.default
        let main = OperationQueue.main
        observers.append(nc.addObserver(forName: UIApplication.protectedDataWillBecomeUnavailableNotification, object: nil, queue: main) { [weak self] _ in
            if Self.hasPasscode() { self?.onLocked() }
        })
        observers.append(nc.addObserver(forName: UIApplication.protectedDataDidBecomeAvailableNotification, object: nil, queue: main) { [weak self] _ in
            if Self.hasPasscode() { self?.onUnlocked() }
        })
        observers.append(nc.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: main) { [weak self] _ in
            if !Self.hasPasscode() { self?.onLocked() }
        })
        observers.append(nc.addObserver(forName: UIApplication.willEnterForegroundNotification, object: nil, queue: main) { [weak self] _ in
            if !Self.hasPasscode() { self?.onUnlocked() }
        })
        observers.append(nc.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: main) { [weak self] n in
            self?.onInterruption(n)
        })
        observers.append(nc.addObserver(forName: AVAudioSession.mediaServicesWereResetNotification, object: nil, queue: main) { [weak self] _ in
            self?.micStopped(.micFailed)
        })
        observers.append(nc.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: main) { [weak self] _ in
            self?.restartEngineAfterChange()
        })
    }

    private func unregisterObservers() {
        observers.forEach { NotificationCenter.default.removeObserver($0) }
        observers.removeAll()
    }

    static func hasPasscode() -> Bool {
        #if targetEnvironment(simulator)
        // 시뮬레이터는 데이터 보호가 없어 잠김 알림이 오지 않는다 — 백그라운드를 잠김으로 본다
        return false
        #else
        return LAContext().canEvaluatePolicy(.deviceOwnerAuthentication, error: nil)
        #endif
    }

    private func isLockedNow() -> Bool {
        if Self.hasPasscode() { return !UIApplication.shared.isProtectedDataAvailable }
        return UIApplication.shared.applicationState == .background
    }

    /// 안드로이드 onScreenOff 와 같다.
    private func onLocked() {
        NSLog("[SleepRecorder] 잠김 (측정 중=\(store.isActive), 분석 중=\(recording))")
        guard armed else { return }
        let t = now()
        if store.isActive {
            if sessionStartMs == 0 { sessionStartMs = store.startedAt }
            if SleepAuto.pastHardEnd(sessionStartMs: sessionStartMs, nowMs: t) {
                endSession(normal: true)
                return
            }
            if !recording { resumeAnalysis(t) }
        } else if SleepAuto.inNight(t) {
            sessionStartMs = t
            store.beginSession(t)
            startAnalysis()
        }
    }

    /// 안드로이드 onUnlock 과 같다.
    private func onUnlocked() {
        NSLog("[SleepRecorder] 잠금 해제 (측정 중=\(store.isActive), 분석 중=\(recording))")
        guard armed, store.isActive else { return }
        if sessionStartMs == 0 { sessionStartMs = store.startedAt }
        if SleepAuto.shouldEndOnUnlock(sessionStartMs: sessionStartMs, nowMs: now()) {
            NSLog("[SleepRecorder] 아침 잠금 해제 — 그 밤 측정 끝")
            endSession(normal: true)
        } else if recording {
            pauseAnalysis() // 밤중에 잠금을 풀었다 = 폰을 쓰는 중. 다시 잠기면 이어 잰다
        }
    }

    // ───────────────────────── 분석 켜기/멈추기 ─────────────────────────

    private func startAnalysis() {
        if recording { return }
        recording = true
        startSensors()
        queue.async {
            self.analyzer = SleepAnalyzer() // 안드로이드도 녹음을 다시 켤 때마다 새로 만든다
            self.filled = 0
            self.silentFrames = 0
            self.feeding = true
        }
    }

    private func pauseAnalysis() {
        pausedAtMs = now()
        stopFeeding()
    }

    private func resumeAnalysis(_ t: Int64) {
        if pausedAtMs > 0 {
            let fill = SleepAuto.awakeFill(pausedAtMs: pausedAtMs, resumedAtMs: t)
            queue.async { fill.forEach { self.store.appendEpoch($0) } }
            pausedAtMs = 0
        }
        startAnalysis()
    }

    private func stopFeeding() {
        recording = false
        stopSensors()
        queue.sync { self.feeding = false; self.analyzer = nil }
    }

    // ───────────────────────── 끝내기 ─────────────────────────

    /// 그 밤 측정을 끝내고 마이크를 끈다.
    private func endSession(normal: Bool) {
        stopFeeding()
        queue.sync {} // 남은 조각 처리가 끝난 뒤 마무리
        if store.isActive { store.finishSession(normal: normal) }
        disarm()
    }

    private func disarm() {
        if recording { stopFeeding() }
        stopEngine()
        hardEndTimer?.cancel()
        hardEndTimer = nil
        unregisterObservers()
        armed = false
        sessionStartMs = 0
        pausedAtMs = 0
    }

    /// 마이크가 멈췄을 때(안드로이드 onMicStopped). 끊김이면 그 밤은 끊김으로 끝내고 다시 켜 달라고 알린다.
    private func micStopped(_ reason: StopReason) {
        guard armed else { return }
        switch reason {
        case .micFailed:
            NSLog("[SleepRecorder] 마이크를 쓸 수 없음 — 끊김으로 마무리")
            stopFeeding()
            queue.sync {}
            if store.isActive { store.finishSession(normal: false) }
            disarm()
            postMicFailedNotification()
        case .end:
            endSession(normal: true)
        }
    }

    private func scheduleHardEnd(at ms: Int64) {
        hardEndTimer?.cancel()
        let t = DispatchSource.makeTimerSource(queue: .main)
        t.schedule(deadline: .now() + .milliseconds(Int(max(0, ms - now()))))
        t.setEventHandler { [weak self] in
            NSLog("[SleepRecorder] 오전 9시 — 그 밤 측정 끝")
            self?.micStopped(.end)
        }
        t.resume()
        hardEndTimer = t
    }

    // ───────────────────────── 오디오 ─────────────────────────

    static func micGranted() -> Bool {
        if #available(iOS 17.0, *) { return AVAudioApplication.shared.recordPermission == .granted }
        return AVAudioSession.sharedInstance().recordPermission == .granted
    }

    static func requestMic(_ done: @escaping (Bool) -> Void) {
        if #available(iOS 17.0, *) {
            AVAudioApplication.requestRecordPermission { ok in DispatchQueue.main.async { done(ok) } }
        } else {
            AVAudioSession.sharedInstance().requestRecordPermission { ok in DispatchQueue.main.async { done(ok) } }
        }
    }

    private func startEngine() throws {
        let session = AVAudioSession.sharedInstance()
        do {
            // 다른 앱 소리(백색소음 등)를 끊지 않도록 섞어 쓰고, 자동 음량 조절이 없는 측정 모드로 받는다
            try session.setCategory(.playAndRecord, mode: .measurement, options: [.mixWithOthers, .defaultToSpeaker])
            try session.setActive(true)
        } catch {
            throw ArmError.audio("오디오 세션: \(error.localizedDescription)")
        }
        let engine = AVAudioEngine()
        let input = engine.inputNode
        let inFormat = input.outputFormat(forBus: 0)
        guard inFormat.sampleRate > 0, let conv = AVAudioConverter(from: inFormat, to: targetFormat) else {
            throw ArmError.audio("마이크 입력 형식을 읽지 못함")
        }
        converter = conv
        input.installTap(onBus: 0, bufferSize: 4096, format: inFormat) { [weak self] buffer, _ in
            self?.convertAndQueue(buffer)
        }
        engine.prepare()
        do {
            try engine.start()
        } catch {
            input.removeTap(onBus: 0)
            throw ArmError.audio("마이크 시작: \(error.localizedDescription)")
        }
        self.engine = engine
    }

    private func stopEngine() {
        if let e = engine {
            e.inputNode.removeTap(onBus: 0)
            e.stop()
        }
        engine = nil
        converter = nil
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    /// 마이크 장치가 바뀌면(이어폰 연결 등) 엔진이 멈춘다 — 다시 켜 본다. 백그라운드라 안 되면 끊김.
    private func restartEngineAfterChange() {
        guard armed else { return }
        if let e = engine { e.inputNode.removeTap(onBus: 0); e.stop() }
        engine = nil
        do { try startEngine() } catch { micStopped(.micFailed) }
    }

    /// 전화 등으로 마이크를 뺏긴 경우. 뺏긴 동안은 '깸'으로 채우고, 돌려받으면 다시 켜 본다.
    private func onInterruption(_ n: Notification) {
        guard armed, let raw = n.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
              let type = AVAudioSession.InterruptionType(rawValue: raw) else { return }
        switch type {
        case .began:
            if recording { pauseAnalysis() }
        case .ended:
            do {
                try AVAudioSession.sharedInstance().setActive(true)
                if engine?.isRunning != true { try engine?.start() }
                if isLockedNow() { onLocked() }
            } catch {
                micStopped(.micFailed)
            }
        @unknown default:
            break
        }
    }

    /// 마이크 소리 → 16kHz 한 채널 16비트로 바꿔 분석 줄에 넘긴다.
    private func convertAndQueue(_ buffer: AVAudioPCMBuffer) {
        guard let conv = converter else { return }
        let ratio = targetFormat.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio) + 32
        guard let out = AVAudioPCMBuffer(pcmFormat: targetFormat, frameCapacity: capacity) else { return }
        var given = false
        var err: NSError?
        let status = conv.convert(to: out, error: &err) { _, outStatus in
            if given {
                outStatus.pointee = .noDataNow
                return nil
            }
            given = true
            outStatus.pointee = .haveData
            return buffer
        }
        guard status != .error, let ch = out.int16ChannelData, out.frameLength > 0 else { return }
        let samples = Array(UnsafeBufferPointer(start: ch[0], count: Int(out.frameLength)))
        let ts = now()
        queue.async { self.feed(samples, receivedAtMs: ts) }
    }

    /// 분석 줄: 0.01초(160개)씩 잘라 분석기에 넣는다. 안드로이드 recordLoop 의 안쪽과 같다.
    private func feed(_ samples: [Int16], receivedAtMs: Int64) {
        guard feeding, let analyzer = analyzer else { return }
        let total = samples.count
        var idx = 0
        while idx < total {
            let take = min(SleepAnalyzer.frameSamples - filled, total - idx)
            for k in 0..<take { frame[filled + k] = samples[idx + k] }
            filled += take
            idx += take
            if filled < SleepAnalyzer.frameSamples { break }
            filled = 0

            let allZero = !frame.contains { $0 != 0 }
            silentFrames = allZero ? silentFrames + 1 : 0
            if silentFrames >= Self.silentFrameLimit {
                feeding = false
                DispatchQueue.main.async { self.micStopped(.micFailed) }
                return
            }
            // 조각의 끝 시각: 이 묶음을 받은 시각에서 남은 샘플만큼 거슬러 간다
            let remaining = Int64(total - idx)
            let frameEndMs = receivedAtMs - remaining * 1000 / Int64(SleepAnalyzer.sampleRate)
            let epoch = frame.withUnsafeBufferPointer { analyzer.process($0, nowMs: frameEndMs) }
            if let e = epoch {
                store.appendEpoch(e)
                store.appendSensor(epochEndMs: e.endMs, reading: sensorEpoch.take())
            }
            for ev in analyzer.drainEvents() { store.appendEvent(midMs: ev.midMs, type: ev.type, durationMs: ev.durationMs) }
        }
    }

    // ───────────────────────── 움직임 센서(기록 전용) ─────────────────────────

    private func startSensors() {
        guard motion.isAccelerometerAvailable, !motion.isAccelerometerActive else { return }
        sensorEpoch.reset()
        motion.accelerometerUpdateInterval = 0.2 // 안드로이드 SENSOR_DELAY_NORMAL 과 비슷하게
        let g = SensorEpoch.gravity
        motion.startAccelerometerUpdates(to: sensorQueue) { [weak self] data, _ in
            guard let a = data?.acceleration else { return }
            // CoreMotion 은 g 단위·반대 방향(화면이 위면 z = −1) → 안드로이드처럼 m/s²·화면이 위면 +로
            self?.sensorEpoch.onAccel(Float(-a.x) * g, Float(-a.y) * g, Float(-a.z) * g)
        }
    }

    private func stopSensors() {
        if motion.isAccelerometerActive { motion.stopAccelerometerUpdates() }
    }

    // ───────────────────────── 알림 ─────────────────────────

    private func postMicFailedNotification() {
        let c = UNMutableNotificationContent()
        c.title = "수면 측정이 멈췄어요"
        c.body = "마이크를 쓸 수 없어 오늘 밤 측정을 마쳤어요. 앱을 열어 다시 시작할 수 있어요."
        let req = UNNotificationRequest(identifier: Self.micFailedNotificationId, content: c, trigger: nil)
        UNUserNotificationCenter.current().add(req)
    }

    private func clearMicFailedNotification() {
        UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [Self.micFailedNotificationId])
    }
}
