package ai.alpeak.app

import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.VibrationEffect
import android.os.Vibrator
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat

/** A rest between two sets: when it is over (ms since 1970), its words, whether the phone says
 *  "Go" at its end (`alert`: not when a watch does), and whether that makes a sound. */
data class Rest(
    val until: Long, val channel: String, val rest: String, val go: String,
    val name: String, val detail: String, val alert: Boolean, val sound: Boolean,
)

/**
 * The rest on the lock screen and in the status bar: a notification that counts down by
 * itself, then "Go" with a sound and a buzz if the app is not in front. A short foreground
 * service, so the phone does not put the app to sleep before the rest is over. Android gives
 * one about three minutes after the app was last in front: a longer rest keeps counting on
 * the lock screen, but its "Go" may then come late or not at all. A rest that starts with the
 * app out of sight (a set ended on the watch) is the countdown alone: Android starts no service then.
 */
class RestService : Service() {
    private val alarms by lazy { getSystemService(AlarmManager::class.java) }
    private val notifications by lazy { getSystemService(NotificationManager::class.java) }
    private val whenOver = AlarmManager.OnAlarmListener { over() }
    private val main = Handler(Looper.getMainLooper())
    private val timer = Runnable { over() }
    private var rest: Rest? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        running = this
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val next = pending
        if (next == null) stopSelf() else count(next)
        return START_NOT_STICKY
    }

    private fun count(next: Rest) {
        rest = next
        val left = next.until - System.currentTimeMillis()
        if (left <= 0) return over()
        // The service takes the countdown away itself at the end; the timeout is only a net.
        val shown = countdown(this, next, left + 30_000)
        // Only an app in front may start the three minutes again.
        if (appInFront) ServiceCompat.startForeground(this, COUNTING, shown, ServiceInfo.FOREGROUND_SERVICE_TYPE_SHORT_SERVICE)
        else notifications.notify(COUNTING, shown)
        unset()
        // With a listener an exact alarm needs no permission, except on Android 12 and 13, where
        // the athlete can take it back: then a plain timer, late if the phone is fast asleep.
        try {
            alarms.setExact(AlarmManager.RTC_WAKEUP, next.until, "alpeak:rest", whenOver, main)
        } catch (e: SecurityException) {
            main.postDelayed(timer, left)
        }
    }

    private fun over() {
        val done = rest ?: return
        rest = null
        if (!appInFront && done.alert) {
            notifications.notify(
                OVER,
                builder(this, done).setContentTitle(done.go).setContentText("${done.name} · ${done.detail}")
                    .setAutoCancel(true).setSilent(!done.sound).setTimeoutAfter(10 * 60_000).build(),
            )
            if (!done.sound) getSystemService(Vibrator::class.java).vibrate(VibrationEffect.createWaveform(BUZZ, -1))
        }
        stopSelf()
    }

    /** The three minutes are up: the countdown stays, without the service. */
    override fun onTimeout(startId: Int) {
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_DETACH)
    }

    private fun unset() {
        alarms.cancel(whenOver)
        main.removeCallbacks(timer)
    }

    override fun onDestroy() {
        unset()
        notifications.cancel(COUNTING)
        if (running === this) running = null
    }

    companion object {
        private const val CHANNEL = "rest"
        private const val COUNTING = 71
        private const val OVER = 72
        private val BUZZ = longArrayOf(0, 200, 100, 200)

        /** Set by the plugin; everything here runs on the main thread. */
        var appInFront = false
        private var running: RestService? = null
        private var pending: Rest? = null

        /** Shows the rest, or changes the one shown. True when the phone also says it is over. */
        fun show(context: Context, rest: Rest): Boolean {
            clearOver(context)
            pending = rest
            val shown = running
            if (shown != null) shown.count(rest)
            else if (appInFront) context.startService(Intent(context, RestService::class.java))
            else {
                context.getSystemService(NotificationManager::class.java).notify(COUNTING, countdown(context, rest, maxOf(1L, rest.until - System.currentTimeMillis())))
                return false
            }
            return rest.alert
        }

        /** The rest is over or skipped. The page can be a moment ahead of the alarm: the "Go"
         *  still comes then, and stays until the app is opened. */
        fun end(context: Context) {
            pending = null
            val shown = running
            val until = shown?.rest?.until
            if (!appInFront && until != null && until - System.currentTimeMillis() < 1000) shown.over()
            else context.stopService(Intent(context, RestService::class.java))
            context.getSystemService(NotificationManager::class.java).cancel(COUNTING)
        }

        fun clearOver(context: Context) = context.getSystemService(NotificationManager::class.java).cancel(OVER)

        private fun channel(context: Context, rest: Rest) {
            val channel = NotificationChannel(CHANNEL, rest.channel, NotificationManager.IMPORTANCE_HIGH)
            channel.enableVibration(true)
            channel.vibrationPattern = BUZZ
            channel.lockscreenVisibility = NotificationCompat.VISIBILITY_PUBLIC
            context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }

        /** Marked as only for this phone: a watch that shows its notifications would buzz at each rest. */
        private fun countdown(context: Context, rest: Rest, timeout: Long) = builder(context, rest)
            .setContentTitle(rest.name).setContentText(rest.detail).setSubText(rest.rest)
            .setWhen(rest.until).setShowWhen(true).setUsesChronometer(true).setChronometerCountDown(true)
            .setOngoing(true).setSilent(true).setLocalOnly(true).setRequestPromotedOngoing(true)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .setTimeoutAfter(timeout)
            .build()

        private fun builder(context: Context, rest: Rest): NotificationCompat.Builder {
            channel(context, rest)
            val open = Intent(context, MainActivity::class.java).setAction(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
            return NotificationCompat.Builder(context, CHANNEL)
                .setSmallIcon(R.drawable.ic_stat_alpeak)
                .setColor(0xFF0F5E73.toInt())
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setContentIntent(PendingIntent.getActivity(context, 0, open, PendingIntent.FLAG_IMMUTABLE))
        }
    }
}
