import SwiftUI
import Capacitor
import HealthKit
import AVFoundation
import ActivityKit
import UserNotifications

public struct CapacitorView: UIViewControllerRepresentable {
    public func makeUIViewController(context: Context) -> CAPBridgeViewController {
        AlpeakBridgeViewController()
    }

    public func updateUIViewController(_ vc: CAPBridgeViewController, context: Context) {}
}

/// The app's web view, with the app's own native plugins added to the installed ones.
class AlpeakBridgeViewController: CAPBridgeViewController {
    override open func capacitorDidLoad() {
        bridge?.registerPluginInstance(HealthSavePlugin())
        bridge?.registerPluginInstance(WorkoutPhonePlugin())
    }
}

/// Saves a workout done live in Alpeak to Apple Health (src/healthSave.ts), so it shows in
/// Fitness and Health and counts there. The health plugin only reads workouts; writing one
/// takes HKWorkoutBuilder. Asked for once, when the athlete turns saving on.
@objc(HealthSavePlugin)
public class HealthSavePlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "HealthSavePlugin"
    public let jsName = "HealthSave"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "askToSave", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "saveWorkout", returnType: CAPPluginReturnPromise),
    ]

    private let store = HKHealthStore()
    private let energy = HKQuantityType(.activeEnergyBurned)

    /// The system sheet asking to save workouts. Resolves `allowed`: whether Apple Health
    /// lets the app save them now (the athlete can change it later in the Health app).
    @objc func askToSave(_ call: CAPPluginCall) {
        guard HKHealthStore.isHealthDataAvailable() else { return call.resolve(["allowed": false]) }
        let share: Set<HKSampleType> = [HKObjectType.workoutType(), energy]
        store.requestAuthorization(toShare: share, read: nil) { _, error in
            if let error { return call.reject(error.localizedDescription) }
            let allowed = self.store.authorizationStatus(for: HKObjectType.workoutType()) == .sharingAuthorized
            call.resolve(["allowed": allowed])
        }
    }

    /// One strength workout from `start` to `end` (ISO 8601), with its active energy in kcal
    /// when known. Resolves `saved`: false when Apple Health doesn't allow it (nothing asked).
    @objc func saveWorkout(_ call: CAPPluginCall) {
        let iso = ISO8601DateFormatter()
        guard let startText = call.getString("start"), let endText = call.getString("end"),
              let start = iso.date(from: startText), let end = iso.date(from: endText), end > start
        else { return call.reject("start and end are required, start before end") }
        guard HKHealthStore.isHealthDataAvailable(),
              store.authorizationStatus(for: HKObjectType.workoutType()) == .sharingAuthorized
        else { return call.resolve(["saved": false]) }

        let config = HKWorkoutConfiguration()
        config.activityType = .traditionalStrengthTraining
        config.locationType = .indoor
        let builder = HKWorkoutBuilder(healthStore: store, configuration: config, device: .local())
        let kcal = call.getDouble("kcal") ?? 0
        let withEnergy = kcal > 0 && store.authorizationStatus(for: energy) == .sharingAuthorized
        builder.beginCollection(withStart: start) { ok, error in
            guard ok else { return call.reject(error?.localizedDescription ?? "could not start the workout") }
            let finish = {
                builder.endCollection(withEnd: end) { ok, error in
                    guard ok else { return call.reject(error?.localizedDescription ?? "could not end the workout") }
                    builder.finishWorkout { workout, error in
                        if let error { return call.reject(error.localizedDescription) }
                        call.resolve(["saved": workout != nil])
                    }
                }
            }
            guard withEnergy else { return finish() }
            let sample = HKQuantitySample(
                type: self.energy, quantity: HKQuantity(unit: .kilocalorie(), doubleValue: kcal),
                start: start, end: end)
            builder.add([sample]) { _, _ in finish() }
        }
    }
}

/// What the live workout needs from the phone and a web view can't do on iPhone
/// (src/lib/workoutPhone.ts): workout sounds that reach headphones while the phone is on
/// silent, a screen that stays on (the web's own wake lock needs iOS 18.4), and the rest on
/// the lock screen.
@objc(WorkoutPhonePlugin)
public class WorkoutPhonePlugin: CAPPlugin, CAPBridgedPlugin, AVAudioPlayerDelegate {
    public let identifier = "WorkoutPhonePlugin"
    public let jsName = "WorkoutPhone"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "keepAwake", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "play", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "showRest", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "endRest", returnType: CAPPluginReturnPromise),
    ]

    private var player: AVAudioPlayer?

    @objc func keepAwake(_ call: CAPPluginCall) {
        let on = call.getBool("on") ?? false
        DispatchQueue.main.async {
            UIApplication.shared.isIdleTimerDisabled = on
            call.resolve()
        }
    }

    // MARK: The rest on the lock screen (WorkoutTimer/)

    private static let restOver = "rest-over"
    /// One change at a time, in the order asked.
    private var restWork: Task<Void, Never>?

    /// A rest left over from an app that was closed mid-workout.
    override public func load() {
        clearRest()
    }

    /// Shows the rest, or changes the one shown: { until (ms since 1970), total (s), rest, go,
    /// name, detail }. The phone may sleep before it is over, so its end is a notification
    /// too, where the athlete allows them.
    @objc func showRest(_ call: CAPPluginCall) {
        guard #available(iOS 16.2, *), ActivityAuthorizationInfo().areActivitiesEnabled else { return call.resolve() }
        let until = Date(timeIntervalSince1970: (call.getDouble("until") ?? 0) / 1000)
        guard until > Date() else { return call.resolve() }
        let state = RestTimer.ContentState(
            start: min(Date(), until.addingTimeInterval(-(call.getDouble("total") ?? 0))), until: until,
            rest: call.getString("rest") ?? "", go: call.getString("go") ?? "",
            name: call.getString("name") ?? "", detail: call.getString("detail") ?? "")
        notifyWhenOver(state, sound: call.getBool("sound") ?? true)
        let before = restWork
        restWork = Task {
            await before?.value
            let content = ActivityContent(state: state, staleDate: until)
            if let shown = Activity<RestTimer>.activities.first(where: { $0.activityState == .active || $0.activityState == .stale }) {
                await shown.update(content)
            } else {
                _ = try? Activity.request(attributes: RestTimer(), content: content)
            }
            call.resolve()
        }
    }

    @objc func endRest(_ call: CAPPluginCall) {
        clearRest()
        call.resolve()
    }

    private func clearRest() {
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: [Self.restOver])
        center.removeDeliveredNotifications(withIdentifiers: [Self.restOver])
        guard #available(iOS 16.2, *) else { return }
        let before = restWork
        restWork = Task {
            await before?.value
            for shown in Activity<RestTimer>.activities { await shown.end(nil, dismissalPolicy: .immediate) }
        }
    }

    @available(iOS 16.2, *)
    private func notifyWhenOver(_ state: RestTimer.ContentState, sound: Bool) {
        let content = UNMutableNotificationContent()
        content.title = state.go
        content.body = "\(state.name) · \(state.detail)"
        content.sound = sound ? .default : nil
        let trigger = UNTimeIntervalNotificationTrigger(timeInterval: max(1, state.until.timeIntervalSinceNow), repeats: false)
        UNUserNotificationCenter.current().add(
            UNNotificationRequest(identifier: Self.restOver, content: content, trigger: trigger))
    }

    /// Tones over the music, which is lowered for as long as they last. With headphones on
    /// they play even when the phone is on silent, and so they do when music is already
    /// playing out loud; otherwise silent stays silent. `tones`: [{ freq (Hz), ms, delay (ms from now) }].
    @objc func play(_ call: CAPPluginCall) {
        let tones = (call.getArray("tones") ?? []).compactMap { $0 as? JSObject }.map {
            (freq: Self.number($0["freq"]), ms: Self.number($0["ms"]), delay: Self.number($0["delay"]))
        }
        DispatchQueue.main.async {
            do {
                let session = AVAudioSession.sharedInstance()
                let ownSpeaker = session.currentRoute.outputs.allSatisfy { $0.portType == .builtInSpeaker }
                if ownSpeaker && !session.isOtherAudioPlaying {
                    try session.setCategory(.ambient, options: [.mixWithOthers])
                } else {
                    try session.setCategory(.playback, options: [.mixWithOthers, .duckOthers])
                }
                try session.setActive(true)
                let player = try AVAudioPlayer(data: Self.wav(tones))
                player.delegate = self
                self.player = player
                player.play()
                call.resolve()
            } catch {
                call.reject(error.localizedDescription)
            }
        }
    }

    /// The last tone is over: the music comes back up.
    public func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        guard player === self.player else { return }
        self.player = nil
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    private static func number(_ value: JSValue?) -> Double {
        (value as? NSNumber)?.doubleValue ?? 0
    }

    /// The tones as a sound file: the same sine with a quieter octave above it, fading in and
    /// out, as the web app makes (src/lib/cue.ts).
    private static func wav(_ tones: [(freq: Double, ms: Double, delay: Double)]) -> Data {
        let rate = 44_100.0
        let length = tones.map { $0.delay + $0.ms }.max() ?? 0
        var samples = [Double](repeating: 0, count: Int(rate * length / 1000) + 1)
        for tone in tones {
            let start = Int(rate * tone.delay / 1000)
            let count = Int(rate * tone.ms / 1000)
            for i in 0..<count where start + i < samples.count {
                let time = Double(i) / rate
                let rise = min(1, time / 0.01)
                let fall = pow(0.0002, max(0, time - 0.01) / max(0.01, tone.ms / 1000 - 0.01))
                let wave = sin(2 * .pi * tone.freq * time) + 0.25 * sin(4 * .pi * tone.freq * time)
                samples[start + i] += 0.5 * rise * fall * wave
            }
        }
        var data = Data()
        func put<T: FixedWidthInteger>(_ value: T) {
            withUnsafeBytes(of: value.littleEndian) { data.append(contentsOf: $0) }
        }
        let bytes = UInt32(samples.count * 2)
        data.append(contentsOf: Array("RIFF".utf8)); put(bytes + 36)
        data.append(contentsOf: Array("WAVEfmt ".utf8)); put(UInt32(16))
        put(UInt16(1)); put(UInt16(1)); put(UInt32(rate)); put(UInt32(rate) * 2); put(UInt16(2)); put(UInt16(16))
        data.append(contentsOf: Array("data".utf8)); put(bytes)
        for sample in samples { put(Int16(max(-1, min(1, sample)) * 32_000)) }
        return data
    }
}
