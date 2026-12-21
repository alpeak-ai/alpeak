import SwiftUI
import Capacitor
import HealthKit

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
