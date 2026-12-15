import UIKit
import Capacitor

class AppDelegate: NSObject, UIApplicationDelegate {

    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        AppDelegate.keepWebStorageOutOfBackups()
        return true
    }

    /// The web view's storage (Library/WebKit) holds the sign-in, with its refresh token, and
    /// the cached plan. Keep it out of iCloud and computer backups so a restored copy is never
    /// signed in on another phone; after a restore the athlete signs in again and everything
    /// comes back from the server. The folder is created here if WebKit hasn't yet, so the
    /// flag is on before anything is stored; everything WebKit puts inside is excluded with it.
    static func keepWebStorageOutOfBackups() {
        let fm = FileManager.default
        guard var webKit = fm.urls(for: .libraryDirectory, in: .userDomainMask).first?
            .appendingPathComponent("WebKit", isDirectory: true) else { return }
        if !fm.fileExists(atPath: webKit.path) {
            try? fm.createDirectory(at: webKit, withIntermediateDirectories: true)
        }
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? webKit.setResourceValues(values)
    }

    // Notifications from the coach (src/push.ts): hand Apple's answer to the push plugin.
    func application(_ application: UIApplication,
                     didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        NotificationCenter.default.post(name: .capacitorDidRegisterForRemoteNotifications,
                                        object: deviceToken)
    }

    func application(_ application: UIApplication,
                     didFailToRegisterForRemoteNotificationsWithError error: Error) {
        NotificationCenter.default.post(name: .capacitorDidFailToRegisterForRemoteNotifications,
                                        object: error)
    }

    func application(_ application: UIApplication,
                     configurationForConnecting connectingSceneSession: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let config = UISceneConfiguration(name: "Default Configuration",
                                          sessionRole: connectingSceneSession.role)
        config.delegateClass = SceneDelegate.self
        return config
    }

    func application(
        _ application: UIApplication,
        supportedInterfaceOrientationsFor window: UIWindow?
    ) -> UIInterfaceOrientationMask {
        ApplicationDelegateProxy.shared.application(application, supportedInterfaceOrientationsFor: window)
    }
}
