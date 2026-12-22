import ActivityKit
import Foundation

/// The rest between two sets, as the lock screen and the Dynamic Island show it. Shared by
/// the app, which starts it (WorkoutPhonePlugin), and the extension, which draws it. Every
/// word comes from the app, already in the athlete's language.
@available(iOS 16.2, *)
struct RestTimer: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        var start: Date
        var until: Date
        /// "Rest", and "Go" once the time is up.
        var rest: String
        var go: String
        /// What comes next: "Goblet Squat", "Set 2 of 3 · 14 kg × 6–12".
        var name: String
        var detail: String
    }
}
