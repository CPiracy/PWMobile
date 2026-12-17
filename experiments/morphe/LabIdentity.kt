package app.template.patches.lab

import app.morphe.patcher.patch.ApkFileType
import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import app.morphe.patcher.patch.patch
import app.morphe.patcher.patch.resourceFile
import app.morphe.patcher.patch.resourceXml

private fun target(name: String, id: String, version: String) = Compatibility(
    name = name,
    packageName = id,
    apkFileType = ApkFileType.APK,
    targets = listOf(AppTarget(version = version)),
)

@Suppress("unused")
val labIdentity = patch(
    name = "Lab identity",
    description = "Assign a separate package and an original launcher icon.",
) {
    compatibleWith(
        target("Offline practice", "lab.pwm.dialog", "1.0"),
        target("Perfect World", "com.pwrd.pwm", "1.799.0"),
    )
    execute {
        val icon = resourceFile("res/drawable/pwm_lab_icon.xml", false)
        check(!icon.exists())
        icon.parentFile.mkdirs()
        icon.writeText(
            """
            <vector xmlns:android="http://schemas.android.com/apk/res/android"
                android:width="108dp" android:height="108dp"
                android:viewportWidth="108" android:viewportHeight="108">
                <path android:fillColor="#143151" android:pathData="M0,0h108v108h-108z"/>
                <path android:fillColor="#61E7CD" android:pathData="M54,19L88,78H20Z"/>
                <path android:fillColor="#143151" android:pathData="M54,39L71,68H37Z"/>
            </vector>
            """.trimIndent()
        )
        resourceXml("AndroidManifest.xml").use { xml ->
            val app = xml.elements("application").single()
            app.setAttribute("android:icon", "@drawable/pwm_lab_icon")
            val original = xml.root.attribute("package")
            val result = when (original) {
                "lab.pwm.dialog" -> "lab.pwm.practice"
                "com.pwrd.pwm" -> "local.pwrd.pwm"
                else -> error("Unexpected input package")
            }
            if (original == "lab.pwm.dialog") {
                xml.elements("instrumentation").single().setAttribute("android:targetPackage", result)
            } else {
                val excluded = setOf(
                    "android.permission.POST_NOTIFICATIONS",
                    "android.permission.ACCESS_NOTIFICATION_POLICY",
                    "com.google.android.c2dm.permission.RECEIVE",
                    "com.google.android.gms.permission.AD_ID",
                    "android.permission.ACCESS_ADSERVICES_ATTRIBUTION",
                    "android.permission.ACCESS_ADSERVICES_AD_ID",
                    "android.permission.ACCESS_ADSERVICES_CUSTOM_AUDIENCE",
                    "android.permission.ACCESS_ADSERVICES_TOPICS",
                    "com.google.android.finsky.permission.BIND_GET_INSTALL_REFERRER_SERVICE",
                    "com.google.android.providers.gsf.permission.READ_GSERVICES",
                    "com.android.vending.BILLING",
                    "com.samsung.android.mapsagent.permission.READ_APP_INFO",
                    "com.huawei.appmarket.service.commondata.permission.GET_COMMON_DATA",
                    "android.permission.RECEIVE_BOOT_COMPLETED",
                    "android.permission.READ_MEDIA_IMAGES",
                    "android.permission.ACCESS_MEDIA_LOCATION",
                )
                val unwanted = xml.elements("uses-permission").filter {
                    it.attribute("android:name") in excluded
                }.toList()
                check(unwanted.map { it.attribute("android:name") }.toSet() == excluded)
                unwanted.forEach { it.remove() }
                val permission = "$original.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION"
                for (tag in listOf("permission", "uses-permission")) {
                    val node = xml.elements(tag).single { it.attribute("android:name") == permission }
                    node.setAttribute("android:name", "$result.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION")
                }
                for (provider in xml.elements("provider")) {
                    val authority = provider.attribute("android:authorities") ?: continue
                    val updated = when {
                        authority.startsWith("$original.") -> result + authority.removePrefix(original)
                        authority == "com.facebook.app.FacebookContentProvider435293627219396" ->
                            "$result.FacebookContentProvider"
                        else -> continue
                    }
                    provider.setAttribute("android:authorities", updated)
                }
            }
            xml.root.setAttribute("package", result)
        }
    }
}
