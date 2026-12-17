import UIKit
import Capacitor

// iOS 27 SDK 로 빌드한 앱은 UIScene 수명주기를 쓰지 않으면 iOS 27 기기에서 켜자마자 종료된다
// (1.0.4 (16) 사고, 2026-12-17). 창은 Info.plist 의 UISceneStoryboardFile(Main) 이 만들고,
// 앱으로 돌아오는 URL·유니버설 링크(카카오 로그인 콜백 등)는 예전처럼 Capacitor 로 넘긴다.
class SceneDelegate: UIResponder, UIWindowSceneDelegate {

    var window: UIWindow?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
        guard scene is UIWindowScene else { return }
        // 앱이 꺼져 있을 때 링크로 켜진 경우 — 웹뷰가 준비된 뒤 Capacitor 가 처리하도록 넘긴다
        if let ctx = connectionOptions.urlContexts.first {
            _ = ApplicationDelegateProxy.shared.application(UIApplication.shared, open: ctx.url, options: [:])
        }
        if let activity = connectionOptions.userActivities.first(where: { $0.activityType == NSUserActivityTypeBrowsingWeb }) {
            _ = ApplicationDelegateProxy.shared.application(UIApplication.shared, continue: activity, restorationHandler: { _ in })
        }
    }

    func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {
        for ctx in URLContexts {
            _ = ApplicationDelegateProxy.shared.application(UIApplication.shared, open: ctx.url, options: [:])
        }
    }

    func scene(_ scene: UIScene, continue userActivity: NSUserActivity) {
        _ = ApplicationDelegateProxy.shared.application(UIApplication.shared, continue: userActivity, restorationHandler: { _ in })
    }
}
