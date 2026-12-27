package ai.alpeak.app

import android.Manifest
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.WindowManager
import androidx.core.app.NotificationManagerCompat
import com.getcapacitor.JSObject
import com.getcapacitor.PermissionState
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import com.getcapacitor.annotation.Permission
import com.getcapacitor.annotation.PermissionCallback

/** What the live workout asks of the phone itself (src/lib/workoutPhone.ts), as the iPhone
 *  app does in ios/App/App/CapacitorView.swift. */
@CapacitorPlugin(
    name = "WorkoutPhone",
    permissions = [Permission(alias = "notifications", strings = [Manifest.permission.POST_NOTIFICATIONS])],
)
class WorkoutPhonePlugin : Plugin() {
    private val main = Handler(Looper.getMainLooper())
    private val audio by lazy { context.getSystemService(AudioManager::class.java) }

    /** Lowers the music; held from the first tone until a moment after the last one. */
    private val lowered = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
        .setAudioAttributes(
            AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                .build(),
        )
        .setOnAudioFocusChangeListener({ }, main)
        .build()
    private val giveBack = Runnable { audio.abandonAudioFocusRequest(lowered) }

    override fun handleOnStart() {
        RestService.appInFront = true
        RestService.clearOver(context)
    }

    override fun handleOnStop() {
        RestService.appInFront = false
    }

    override fun handleOnDestroy() {
        main.removeCallbacks(giveBack)
        giveBack.run()
        RestService.end(context)
    }

    @PluginMethod
    fun keepAwake(call: PluginCall) {
        val on = call.getBoolean("on", false) == true
        main.post {
            activity.window.run {
                if (on) addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                else clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            }
            call.resolve()
        }
    }

    /** The web view plays the tones itself, silent mode or not (`web`): this lowers the music
     *  under them. The countdown's ticks are a second apart, so it stays low between them. */
    @PluginMethod
    fun play(call: PluginCall) {
        val tones = call.getArray("tones")
        val length = (0 until tones.length()).maxOfOrNull { i ->
            tones.getJSONObject(i).run { optLong("delay") + optLong("ms") }
        } ?: 0L
        main.post {
            main.removeCallbacks(giveBack)
            audio.requestAudioFocus(lowered)
            main.postDelayed(giveBack, length + 1200)
            call.resolve(JSObject().put("web", true))
        }
    }

    /** The rest on the lock screen (RestService). It is a notification, which Android 13+
     *  shows only if allowed: asked for once, on the first rest. Resolves `alerts`: whether
     *  the phone itself says when the rest is over while the app is not in front. */
    @PluginMethod
    fun showRest(call: PluginCall) {
        if (!allowed() && Build.VERSION.SDK_INT >= 33 && RestService.appInFront &&
            getPermissionState("notifications") == PermissionState.PROMPT
        ) {
            requestPermissionForAlias("notifications", call, "notificationsAnswered")
        } else {
            show(call)
        }
    }

    @PermissionCallback
    private fun notificationsAnswered(call: PluginCall) = show(call)

    private fun allowed() = NotificationManagerCompat.from(context).areNotificationsEnabled()

    private fun show(call: PluginCall) {
        val rest = Rest(
            until = call.data.optLong("until"), channel = call.getString("channel") ?: "", rest = call.getString("rest") ?: "",
            go = call.getString("go") ?: "", name = call.getString("name") ?: "", detail = call.getString("detail") ?: "",
            alert = call.getBoolean("alert", true) == true, sound = call.getBoolean("sound", true) == true,
        )
        main.post {
            val shown = try {
                allowed() && rest.until > System.currentTimeMillis() && RestService.show(context, rest)
            } catch (e: Exception) {
                Log.e("WorkoutPhone", "The rest is not on the lock screen", e)
                false
            }
            call.resolve(JSObject().put("alerts", shown))
        }
    }

    @PluginMethod
    fun endRest(call: PluginCall) {
        main.post {
            RestService.end(context)
            call.resolve()
        }
    }
}
