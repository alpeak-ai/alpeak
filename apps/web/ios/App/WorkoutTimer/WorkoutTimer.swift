import ActivityKit
import SwiftUI
import WidgetKit

@main
struct WorkoutTimerBundle: WidgetBundle {
    var body: some Widget {
        RestTimerActivity()
    }
}

/// The rest screen of the live workout, on the lock screen and in the Dynamic Island: the
/// clock counts down by itself, and a tap opens the workout.
struct RestTimerActivity: Widget {
    private let teal = Color(red: 0.06, green: 0.37, blue: 0.45)
    private let light = Color(red: 0.49, green: 0.85, blue: 0.9)

    var body: some WidgetConfiguration {
        ActivityConfiguration(for: RestTimer.self) { context in
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .center) {
                    next(context.state)
                    Spacer(minLength: 12)
                    clock(context).font(.system(size: 40, weight: .bold, design: .rounded))
                }
                if !context.isStale {
                    ProgressView(timerInterval: context.state.start...context.state.until, countsDown: true,
                                 label: { EmptyView() }, currentValueLabel: { EmptyView() })
                        .tint(.white)
                }
            }
            .foregroundStyle(.white)
            .padding(16)
            .activityBackgroundTint(teal)
            .activitySystemActionForegroundColor(.white)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Text(context.isStale ? context.state.go : context.state.rest).font(.headline).foregroundStyle(light)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    clock(context).font(.title2.bold())
                }
                DynamicIslandExpandedRegion(.bottom) {
                    next(context.state).frame(maxWidth: .infinity, alignment: .leading)
                }
            } compactLeading: {
                Image(systemName: "timer").foregroundStyle(light)
            } compactTrailing: {
                clock(context).frame(maxWidth: 48)
            } minimal: {
                Image(systemName: "timer").foregroundStyle(light)
            }
            .keylineTint(light)
        }
    }

    /// The time left; "Go" once it is up (the app may be asleep, so nothing else says it).
    @ViewBuilder
    private func clock(_ context: ActivityViewContext<RestTimer>) -> some View {
        if context.isStale {
            Text(context.state.go)
        } else {
            Text(timerInterval: context.state.start...context.state.until, countsDown: true)
                .monospacedDigit()
                .multilineTextAlignment(.trailing)
        }
    }

    private func next(_ state: RestTimer.ContentState) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(state.name).font(.headline).lineLimit(1)
            Text(state.detail).font(.subheadline).opacity(0.85).lineLimit(1)
        }
    }
}
