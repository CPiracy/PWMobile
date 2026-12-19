package app.template.patches.lab

import app.morphe.patcher.patch.resourcePatch
import app.morphe.patcher.patch.ApkFileType
import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import org.w3c.dom.Element

// Manifest opt-out flags that turn off Firebase / Google Analytics collection
// without bytecode changes (mirrors Morphe "Disable trackers" / adobo
// "Deactivate Firebase Analytics"). Existing entries are overwritten.
private val analyticsOffFlags = mapOf(
    "firebase_analytics_collection_deactivated" to "true",
    "firebase_analytics_collection_enabled" to "false",
    "firebase_crashlytics_collection_enabled" to "false",
    "firebase_sessions_enabled" to "false",
    "firebase_data_collection_default_enabled" to "false",
    "firebase_performance_collection_enabled" to "false",
    "firebase_performance_collection_deactivated" to "true",
    "google_analytics_adid_collection_enabled" to "false",
    "google_analytics_ssaid_collection_enabled" to "false",
    "google_analytics_default_allow_analytics_storage" to "false",
    "google_analytics_default_allow_ad_storage" to "false",
    "google_analytics_default_allow_ad_user_data" to "false",
    "google_analytics_default_allow_ad_personalization_signals" to "false",
    // Facebook ads / auto event logging.
    "com.facebook.sdk.AdvertiserIDCollectionEnabled" to "false",
    "com.facebook.sdk.AutoLogAppEventsEnabled" to "false",
)

// Declared third-party analytics/ads components to disable in the manifest.
private fun isAnalyticsComponent(name: String): Boolean =
    name.startsWith("com.adjust.") ||
        name.startsWith("com.appsflyer.") ||
        name.startsWith("com.facebook.") ||
        name.startsWith("com.moengage.") ||
        name.startsWith("com.comscore.") ||
        name.startsWith("com.amplitude.") ||
        name.startsWith("com.mixpanel.") ||
        name.startsWith("com.google.android.gms.analytics.") ||
        name.startsWith("com.google.android.gms.tagmanager.") ||
        name.startsWith("com.google.android.gms.measurement.") ||
        name.startsWith("io.sentry.")

@Suppress("unused")
val disableGoogleAnalytics = resourcePatch(
    name = "Disable Google/Firebase analytics (lab isolation)",
    description = "Manifest opt-out for Firebase Analytics/Crashlytics/Sessions/Performance and " +
        "Google ad-id, Facebook ad-id/auto-events; disables declared analytics/ads components. " +
        "WPSDK/game telemetry is NOT covered here and is isolated separately.",
) {
    compatibleWith(
        Compatibility(
            name = "Perfect World",
            packageName = "com.pwrd.pwm",
            apkFileType = ApkFileType.APK,
            targets = listOf(AppTarget(version = "1.799.0")),
        )
    )
    execute {
        document("AndroidManifest.xml").use { document ->
            val application = document.getElementsByTagName("application").item(0) as? Element
                ?: error("AndroidManifest.xml has no <application>")
            val existing = mutableSetOf<String>()
            val metadata = application.getElementsByTagName("meta-data")
            for (i in 0 until metadata.length) {
                val node = metadata.item(i) as? Element ?: continue
                val name = node.getAttribute("android:name")
                analyticsOffFlags[name]?.let { node.setAttribute("android:value", it) }
                existing.add(name)
            }
            analyticsOffFlags.forEach { (name, value) ->
                if (name in existing) return@forEach
                val node = document.createElement("meta-data")
                node.setAttribute("android:name", name)
                node.setAttribute("android:value", value)
                application.appendChild(node)
            }
            // Disable declared analytics/ads activities/services/receivers/providers.
            for (tag in listOf("activity", "service", "receiver", "provider")) {
                val nodes = application.getElementsByTagName(tag)
                for (i in 0 until nodes.length) {
                    val node = nodes.item(i) as? Element ?: continue
                    val name = node.getAttribute("android:name")
                    if (isAnalyticsComponent(name)) node.setAttribute("android:enabled", "false")
                }
            }
        }
    }
}
