package ai.alpeak.app

import android.util.Log
import androidx.activity.result.ActivityResult
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.ActiveCaloriesBurnedRecord
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.metadata.Metadata
import androidx.health.connect.client.units.Energy
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.ActivityCallback
import com.getcapacitor.annotation.CapacitorPlugin
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/**
 * Saves a workout done live in Alpeak to Health Connect (src/healthSave.ts), so it shows
 * in the phone's health apps and counts there. The health plugin only reads workouts;
 * writing one is an ExerciseSessionRecord. Asked for once, when the athlete turns saving on.
 */
@CapacitorPlugin(name = "HealthSave")
class HealthSavePlugin : Plugin() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val exercise = HealthPermission.getWritePermission(ExerciseSessionRecord::class)
    private val calories = HealthPermission.getWritePermission(ActiveCaloriesBurnedRecord::class)

    private fun client(): HealthConnectClient? =
        if (HealthConnectClient.getSdkStatus(context) == HealthConnectClient.SDK_AVAILABLE) HealthConnectClient.getOrCreate(context) else null

    private fun PluginCall.launch(block: suspend PluginCall.() -> Unit) {
        val call = this
        scope.launch {
            try {
                call.block()
            } catch (e: Exception) {
                Log.e("HealthSave", "Health Connect call failed", e)
                call.reject(e.message ?: "Health Connect call failed", null, e)
            }
        }
    }

    private fun allowed(granted: Set<String>) = JSObject().put("allowed", granted.contains(exercise))

    /** The Health Connect screen asking to save workouts. Resolves `allowed`. */
    @PluginMethod
    fun askToSave(call: PluginCall) = call.launch {
        val hc = client() ?: return@launch resolve(JSObject().put("allowed", false))
        val granted = hc.permissionController.getGrantedPermissions()
        if (granted.contains(exercise)) return@launch resolve(allowed(granted))
        val intent = PermissionController.createRequestPermissionResultContract().createIntent(context, setOf(exercise, calories))
        startActivityForResult(this, intent, "asked")
    }

    @ActivityCallback
    private fun asked(call: PluginCall?, @Suppress("UNUSED_PARAMETER") result: ActivityResult) {
        call?.launch {
            val hc = client() ?: return@launch resolve(JSObject().put("allowed", false))
            resolve(allowed(hc.permissionController.getGrantedPermissions()))
        }
    }

    /** One strength workout from `start` to `end` (ISO 8601 with offset), with its active
     *  energy in kcal when known. Resolves `saved`: false when it isn't allowed (nothing asked). */
    @PluginMethod
    fun saveWorkout(call: PluginCall) = call.launch {
        val start = OffsetDateTime.parse(getString("start") ?: "").toInstant()
        val end = OffsetDateTime.parse(getString("end") ?: "").toInstant()
        if (!end.isAfter(start)) return@launch reject("start must be before end")
        val hc = client() ?: return@launch resolve(JSObject().put("saved", false))
        val granted = hc.permissionController.getGrantedPermissions()
        if (!granted.contains(exercise)) return@launch resolve(JSObject().put("saved", false))
        val zone = { at: Instant -> ZoneId.systemDefault().rules.getOffset(at) }
        val records = mutableListOf<androidx.health.connect.client.records.Record>(
            ExerciseSessionRecord(
                startTime = start, startZoneOffset = zone(start),
                endTime = end, endZoneOffset = zone(end),
                exerciseType = ExerciseSessionRecord.EXERCISE_TYPE_STRENGTH_TRAINING,
                metadata = Metadata.manualEntry(),
            ),
        )
        val kcal = getDouble("kcal") ?: 0.0
        if (kcal > 0 && granted.contains(calories)) {
            records += ActiveCaloriesBurnedRecord(
                startTime = start, startZoneOffset = zone(start),
                endTime = end, endZoneOffset = zone(end),
                energy = Energy.kilocalories(kcal),
                metadata = Metadata.manualEntry(),
            )
        }
        hc.insertRecords(records)
        resolve(JSObject().put("saved", true))
    }
}
