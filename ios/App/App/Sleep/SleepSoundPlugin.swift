import Capacitor
import Foundation

/// 요청 창구 — 화면(src/sleep/sleepSound.js)의 요청을 받아 측정기·보관함에 전달한다.
/// 안드로이드 SleepSoundPlugin.java 와 같은 이름·같은 응답 모양에, 아이폰에만 필요한 두 가지를 더한다:
/// startTonight(오늘 밤 측정 시작 — 홈 카드 버튼·밤 9시 알림), stopTonight(오늘 측정 끝내기).
/// MainViewController(AppleSignInPlugin.swift)가 등록한다.
@objc(SleepSoundPlugin)
public class SleepSoundPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "SleepSoundPlugin"
    public let jsName = "SleepSound"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "checkMicPermission", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "requestMicPermission", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "getStatus", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "setAutoMode", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "ensureAuto", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "startTonight", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "stopTonight", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "getPendingNights", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "markUploaded", returnType: CAPPluginReturnPromise),
    ]

    private var store: SleepSessionStore { SleepSessionStore.shared }
    private var recorder: SleepRecorder { SleepRecorder.shared }

    // ───────── 권한 ─────────

    @objc func checkMicPermission(_ call: CAPPluginCall) {
        call.resolve(["granted": SleepRecorder.micGranted()])
    }

    @objc func requestMicPermission(_ call: CAPPluginCall) {
        if SleepRecorder.micGranted() {
            call.resolve(["granted": true])
            return
        }
        SleepRecorder.requestMic { ok in call.resolve(["granted": ok]) }
    }

    // ───────── 상태 ─────────

    @objc func getStatus(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            self.store.recoverIfStale(recorderArmed: self.recorder.armed)
            let now = SleepAuto.ms(Date())
            // 오늘 밤 측정을 시작할 수 있는지 — 수면 기록이 켜져 있고, 밤 구간이고, 아직 안 켰을 때.
            // 같은 밤에 이미 끝난 측정이 있어도 다시 시작할 수 있다(사람이 직접 누르는 것이므로)
            let canStart = self.store.isAutoEnabled && !self.recorder.armed && SleepAuto.inNight(now)
            call.resolve([
                "running": self.store.isActive,
                "recording": self.recorder.recording,
                "startedAt": self.store.startedAt,
                "autoEnabled": self.store.isAutoEnabled,
                "autoArmed": self.recorder.armed,
                "canStartTonight": canStart,
                "inNight": SleepAuto.inNight(now),
                "nightStartsAt": SleepAuto.nextNightStartMs(now),
                "lastEmptyAt": self.store.lastEmptyAt,
            ])
        }
    }

    // ───────── 자동 기록 켜기/끄기 ─────────

    /// { enabled } — 켤 때는 마이크 권한이 있어야 한다. 아이폰에서 '켜기'는 밤 9시 알림·홈 카드 버튼을 쓰겠다는 뜻이고,
    /// 마이크는 오늘 밤 측정을 시작할 때(startTonight) 켠다. 끄면 지금 재는 측정도 끝낸다.
    @objc func setAutoMode(_ call: CAPPluginCall) {
        let enabled = call.getBool("enabled") ?? false
        if enabled && !SleepRecorder.micGranted() {
            call.reject("microphone permission not granted", "NO_PERMISSION")
            return
        }
        DispatchQueue.main.async {
            self.store.isAutoEnabled = enabled
            if enabled {
                self.store.recoverIfStale(recorderArmed: self.recorder.armed)
            } else {
                self.recorder.stopTonight()
            }
            call.resolve(["enabled": enabled])
        }
    }

    /// 앱이 열릴 때마다 호출. 아이폰은 앱을 여는 것만으로 측정을 켜지 않는다(사용자가 시작을 눌러야 함).
    @objc func ensureAuto(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            self.store.recoverIfStale(recorderArmed: self.recorder.armed)
            call.resolve(["rearmed": false])
        }
    }

    // ───────── 오늘 밤 시작/끝 ─────────

    @objc func startTonight(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            guard self.store.isAutoEnabled else {
                call.reject("auto mode is off", "AUTO_OFF")
                return
            }
            do {
                self.store.recoverIfStale(recorderArmed: self.recorder.armed)
                try self.recorder.arm()
                call.resolve(["armed": true])
            } catch SleepRecorder.ArmError.notNight {
                call.reject("not in night window", "NOT_NIGHT")
            } catch SleepRecorder.ArmError.noPermission {
                call.reject("microphone permission not granted", "NO_PERMISSION")
            } catch {
                call.reject("could not start microphone: \(error)", "MIC_FAILED")
            }
        }
    }

    @objc func stopTonight(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            self.recorder.stopTonight()
            call.resolve()
        }
    }

    // ───────── 보낼 결과 ─────────

    @objc func getPendingNights(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            self.store.recoverIfStale(recorderArmed: self.recorder.armed)
            call.resolve(["nights": self.store.pendingNights()])
        }
    }

    @objc func markUploaded(_ call: CAPPluginCall) {
        let ids = (call.getArray("sessionIds") as? [String]) ?? []
        store.markUploaded(Set(ids))
        call.resolve()
    }
}
