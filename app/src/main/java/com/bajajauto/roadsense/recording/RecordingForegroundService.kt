package com.bajajauto.roadsense.recording

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.bajajauto.roadsense.R
import com.bajajauto.roadsense.logging.AppLogger
import com.bajajauto.roadsense.ui.MainActivity

/**
 * Foreground service keeping camera, radar USB, IMU, and GNSS acquisition alive
 * whenever the screen turns off or the driver switches apps mid-drive.
 * Dynamically builds its foregroundServiceType mask from granted runtime permissions
 * so Android 14+ (targetSdk 37) never raises SecurityException.
 */
class RecordingForegroundService : Service() {

    private var wakeLock: PowerManager.WakeLock? = null
    private var wifiLock: WifiManager.WifiLock? = null
    private val mainHandler = Handler(Looper.getMainLooper())
    private var adbStopReceiver: BroadcastReceiver? = null
    private val wakeLockRenewalRunnable = object : Runnable {
        override fun run() {
            renewWakeLock()
            mainHandler.postDelayed(this, WAKELOCK_RENEWAL_INTERVAL_MS)
        }
    }
    private val canSyncIdleTimeoutRunnable = Runnable {
        AppLogger.w(TAG, "CANedge post-drive sync idle timeout reached — stopping CAN sync FGS")
        stopForegroundSafely()
        stopSelf()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        ensureNotificationChannel()
        registerDebugAdbStopReceiver()
    }

    private fun registerDebugAdbStopReceiver() {
        val isDebuggable = (applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0
        if (!isDebuggable || adbStopReceiver != null) return

        val receiver = object : BroadcastReceiver() {
            override fun onReceive(context: Context?, intent: Intent?) {
                if (intent?.action == ACTION_STOP_RECORDING) {
                    AppLogger.i(TAG, "Stop action received via ADB debug broadcast")
                    mainHandler.post {
                        onStopRequested?.invoke()
                    }
                    stopForegroundSafely()
                    stopSelf()
                }
            }
        }
        try {
            ContextCompat.registerReceiver(
                this,
                receiver,
                IntentFilter(ACTION_STOP_RECORDING),
                ContextCompat.RECEIVER_EXPORTED
            )
            adbStopReceiver = receiver
        } catch (e: Exception) {
            AppLogger.w(TAG, "Failed to register debug ADB stop receiver: ${e.message}")
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent == null) {
            AppLogger.w(TAG, "RecordingForegroundService started/restarted with null intent — stopping cleanly")
            mainHandler.removeCallbacks(canSyncIdleTimeoutRunnable)
            mainHandler.removeCallbacks(wakeLockRenewalRunnable)
            stopForegroundSafely()
            stopSelf()
            return START_NOT_STICKY
        }

        if (intent.action == ACTION_STOP_RECORDING) {
            AppLogger.i(TAG, "Stop action tapped from persistent recording notification")
            mainHandler.removeCallbacks(canSyncIdleTimeoutRunnable)
            mainHandler.post {
                onStopRequested?.invoke()
            }
            stopForegroundSafely()
            stopSelf()
            return START_NOT_STICKY
        }

        if (intent.action == ACTION_STOP_CAN_SYNC) {
            AppLogger.i(TAG, "Stop CAN sync action tapped from notification")
            mainHandler.removeCallbacks(canSyncIdleTimeoutRunnable)
            stopForegroundSafely()
            stopSelf()
            return START_NOT_STICKY
        }

        if (intent.action == ACTION_SWITCH_TO_CAN_SYNC) {
            val pendingCount = intent.getIntExtra(EXTRA_PENDING_COUNT, 0)
            acquireWakeLock()
            acquireWifiLock()
            mainHandler.removeCallbacks(canSyncIdleTimeoutRunnable)
            mainHandler.postDelayed(canSyncIdleTimeoutRunnable, CAN_SYNC_MAX_TIMEOUT_MS)
            val notification = buildCanSyncNotification(pendingCount)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                try {
                    startForeground(
                        NOTIFICATION_ID,
                        notification,
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
                    )
                } catch (e: Exception) {
                    AppLogger.w(TAG, "Could not transition FGS to CAN_SYNC DATA_SYNC type: ${e.message}")
                }
            } else {
                startForeground(NOTIFICATION_ID, notification)
            }
            AppLogger.i(TAG, "RecordingForegroundService switched to CAN_SYNC mode (pending=$pendingCount)")
            return START_NOT_STICKY
        }

        mainHandler.removeCallbacks(canSyncIdleTimeoutRunnable)
        releaseWifiLock()
        val sessionId = intent.getStringExtra(EXTRA_SESSION_ID) ?: "active_session"
        val hasRadarUsb = intent.getBooleanExtra(EXTRA_HAS_RADAR_USB, false)

        acquireWakeLock()
        val notification = buildNotification(sessionId)
        startForegroundSafely(notification, hasRadarUsb)
        AppLogger.i(TAG, "RecordingForegroundService started for $sessionId (hasRadarUsb=$hasRadarUsb)")
        return START_NOT_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        AppLogger.w(TAG, "Task removed from Recents — requesting synchronous emergency flush before stop")
        mainHandler.removeCallbacks(canSyncIdleTimeoutRunnable)
        mainHandler.removeCallbacks(wakeLockRenewalRunnable)
        val flushCallback = onEmergencyFlushRequested
        if (flushCallback != null) {
            try {
                flushCallback.invoke()
            } catch (e: Exception) {
                AppLogger.e(TAG, "Emergency flush during onTaskRemoved failed: ${e.message}", e)
            }
        } else {
            mainHandler.post {
                onStopRequested?.invoke()
            }
        }
        stopForegroundSafely()
        stopSelf()
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        mainHandler.removeCallbacks(canSyncIdleTimeoutRunnable)
        mainHandler.removeCallbacks(wakeLockRenewalRunnable)
        adbStopReceiver?.let { receiver ->
            try {
                unregisterReceiver(receiver)
            } catch (_: Exception) {
            }
            adbStopReceiver = null
        }
        releaseWifiLock()
        releaseWakeLock()
        stopForegroundSafely()
        AppLogger.i(TAG, "RecordingForegroundService stopped and WakeLock released")
        super.onDestroy()
    }

    private fun startForegroundSafely(notification: Notification, hasRadarUsb: Boolean) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            startForeground(NOTIFICATION_ID, notification)
            return
        }

        val typeMask = resolveServiceTypeMask(hasRadarUsb)
        try {
            startForeground(NOTIFICATION_ID, notification, typeMask)
        } catch (se: SecurityException) {
            AppLogger.w(TAG, "FGS type mask 0x${typeMask.toString(16)} rejected (${se.message}); falling back to DATA_SYNC")
            try {
                startForeground(
                    NOTIFICATION_ID,
                    notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
                )
            } catch (e: Exception) {
                AppLogger.e(TAG, "Fallback DATA_SYNC startForeground failed: ${e.message}")
            }
        } catch (e: Exception) {
            AppLogger.e(TAG, "Failed to promote foreground service: ${e.message}", e)
        }
    }

    private fun resolveServiceTypeMask(hasRadarUsb: Boolean): Int {
        var mask = ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                mask = mask or ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA
            }
            val hasFineLoc = ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
            val hasCoarseLoc = ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
            if (hasFineLoc || hasCoarseLoc) {
                mask = mask or ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION
            }
            if (hasRadarUsb) {
                mask = mask or ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE
            }
        }
        return mask
    }

    private fun stopForegroundSafely() {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                stopForeground(STOP_FOREGROUND_REMOVE)
            } else {
                @Suppress("DEPRECATION")
                stopForeground(true)
            }
        } catch (_: Exception) {
        }
    }

    private fun acquireWakeLock() {
        try {
            val pm = getSystemService(Context.POWER_SERVICE) as? PowerManager ?: return
            val existing = wakeLock
            if (existing == null) {
                wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, WAKELOCK_TAG).apply {
                    setReferenceCounted(false)
                    acquire(WAKELOCK_WINDOW_MS)
                }
            } else {
                existing.acquire(WAKELOCK_WINDOW_MS)
            }
            mainHandler.removeCallbacks(wakeLockRenewalRunnable)
            mainHandler.postDelayed(wakeLockRenewalRunnable, WAKELOCK_RENEWAL_INTERVAL_MS)
        } catch (e: Exception) {
            AppLogger.w(TAG, "Could not acquire PARTIAL_WAKE_LOCK: ${e.message}")
        }
    }

    private fun renewWakeLock() {
        try {
            val lock = wakeLock ?: return
            lock.acquire(WAKELOCK_WINDOW_MS)
            AppLogger.d(TAG, "Renewed PARTIAL_WAKE_LOCK for ${WAKELOCK_WINDOW_MS / 60_000L} min")
        } catch (e: Exception) {
            AppLogger.w(TAG, "Could not renew PARTIAL_WAKE_LOCK: ${e.message}")
        }
    }

    private fun releaseWakeLock() {
        mainHandler.removeCallbacks(wakeLockRenewalRunnable)
        try {
            if (wakeLock?.isHeld == true) {
                wakeLock?.release()
            }
        } catch (_: Exception) {
        } finally {
            wakeLock = null
        }
    }

    private fun acquireWifiLock() {
        try {
            if (wifiLock?.isHeld == true) return
            val wm = applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager ?: return
            @Suppress("DEPRECATION")
            val mode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                WifiManager.WIFI_MODE_FULL_LOW_LATENCY
            } else {
                WifiManager.WIFI_MODE_FULL_HIGH_PERF
            }
            wifiLock = wm.createWifiLock(mode, WIFILOCK_TAG).apply {
                setReferenceCounted(false)
                acquire()
            }
        } catch (e: Exception) {
            AppLogger.w(TAG, "Could not acquire WifiLock for CAN sync: ${e.message}")
        }
    }

    private fun releaseWifiLock() {
        try {
            if (wifiLock?.isHeld == true) {
                wifiLock?.release()
            }
        } catch (_: Exception) {
        } finally {
            wifiLock = null
        }
    }

    private fun ensureNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
            if (nm.getNotificationChannel(CHANNEL_ID) == null) {
                val channel = NotificationChannel(
                    CHANNEL_ID,
                    "RoadSense Recording",
                    NotificationManager.IMPORTANCE_LOW
                ).apply {
                    description = "Keeps multi-sensor recording active in background"
                    setSound(null, null)
                    enableVibration(false)
                }
                nm.createNotificationChannel(channel)
            }
        }
    }

    private fun buildCanSyncNotification(pendingCount: Int): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val openPending = PendingIntent.getActivity(
            this,
            0,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val stopCanIntent = Intent(this, RecordingForegroundService::class.java).apply {
            action = ACTION_STOP_CAN_SYNC
        }
        val stopCanPending = PendingIntent.getService(
            this,
            2,
            stopCanIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val text = if (pendingCount > 0) {
            "Syncing $pendingCount pending CANedge2 session(s)..."
        } else {
            "Finalizing CANedge2 post-drive chunk..."
        }
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle("RoadSense CANedge2 Sync")
            .setContentText(text)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setContentIntent(openPending)
            .addAction(0, "Stop Sync Service", stopCanPending)
            .build()
    }

    private fun buildNotification(sessionId: String): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val openPending = PendingIntent.getActivity(
            this,
            0,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val stopIntent = Intent(this, RecordingForegroundService::class.java).apply {
            action = ACTION_STOP_RECORDING
        }
        val stopPending = PendingIntent.getService(
            this,
            1,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle("RoadSense Recording Active")
            .setContentText("Session: $sessionId")
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setContentIntent(openPending)
            .addAction(0, "Stop Recording", stopPending)
            .build()
    }

    companion object {
        private const val TAG = "RecordingFGS"
        private const val CHANNEL_ID = "roadsense_recording"
        private const val NOTIFICATION_ID = 4101
        private const val WAKELOCK_TAG = "RoadSense:RecordingWakeLock"
        private const val WIFILOCK_TAG = "RoadSense:CanSyncWifiLock"
        private const val WAKELOCK_WINDOW_MS = 60L * 60L * 1000L // 1-hour rolling WakeLock window
        private const val WAKELOCK_RENEWAL_INTERVAL_MS = 30L * 60L * 1000L // Renew every 30 min while active
        private const val CAN_SYNC_MAX_TIMEOUT_MS = 5L * 60L * 1000L // 5 min post-drive CAN sync guard
        private const val EXTRA_SESSION_ID = "extra_session_id"
        private const val EXTRA_HAS_RADAR_USB = "extra_has_radar_usb"
        private const val EXTRA_PENDING_COUNT = "extra_pending_count"
        private const val ACTION_STOP_RECORDING = "com.bajajauto.roadsense.action.STOP_RECORDING"
        private const val ACTION_SWITCH_TO_CAN_SYNC = "com.bajajauto.roadsense.action.SWITCH_TO_CAN_SYNC"
        private const val ACTION_STOP_CAN_SYNC = "com.bajajauto.roadsense.action.STOP_CAN_SYNC"

        @Volatile
        var onStopRequested: (() -> Unit)? = null

        @Volatile
        var onEmergencyFlushRequested: (() -> Unit)? = null

        fun start(context: Context, sessionId: String, hasRadarUsb: Boolean) {
            val intent = Intent(context, RecordingForegroundService::class.java).apply {
                putExtra(EXTRA_SESSION_ID, sessionId)
                putExtra(EXTRA_HAS_RADAR_USB, hasRadarUsb)
            }
            try {
                ContextCompat.startForegroundService(context, intent)
            } catch (e: Exception) {
                AppLogger.e(TAG, "Failed to start RecordingForegroundService: ${e.message}", e)
            }
        }

        fun switchToCanSync(context: Context, pendingCount: Int) {
            val intent = Intent(context, RecordingForegroundService::class.java).apply {
                action = ACTION_SWITCH_TO_CAN_SYNC
                putExtra(EXTRA_PENDING_COUNT, pendingCount)
            }
            try {
                ContextCompat.startForegroundService(context, intent)
            } catch (e: Exception) {
                AppLogger.w(TAG, "Failed to switch RecordingForegroundService to CAN_SYNC: ${e.message}")
            }
        }

        fun stop(context: Context) {
            try {
                context.stopService(Intent(context, RecordingForegroundService::class.java))
            } catch (e: Exception) {
                AppLogger.w(TAG, "Failed to stop RecordingForegroundService: ${e.message}")
            }
        }
    }
}
