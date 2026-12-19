"""Check the standalone Global 252 privacy patch using apkanalyzer manifest print."""

import sys
import xml.etree.ElementTree as ET

ANDROID = "{http://schemas.android.com/apk/res/android}"
NAME = ANDROID + "name"
BLOCKED = (
    "com.appsflyer.",
    "com.adjust.",
    "com.google.android.datatransport.",
    "com.google.android.gms.measurement.",
    "com.google.firebase.iid.",
    "com.google.firebase.messaging.",
    "com.google.firebase.sessions.",
    "com.wanmei.pwim.notification.",
    "com.wpsdk.global.core.moudle.push.",
    "com.wpsdk.global.core.moudle.record.",
    "com.wpsdk.log.",
    "com.navercorp.nng.android.core.jackpot.",
)
REQUIRED = {
    "com.google.firebase.provider.FirebaseInitProvider",
    "com.google.firebase.components.ComponentDiscoveryService",
    "com.facebook.FacebookContentProvider",
}


def check(root):
    """Reject missing core components, active telemetry or reporting registrations."""
    if root.get(ANDROID + "versionCode") != "252":
        raise ValueError("Expected Global 252")
    app = root.find("application")
    if app is None:
        raise ValueError("Missing application")
    components = {
        node.attrib[NAME]: node.get(ANDROID + "enabled", "true")
        for node in app
        if node.tag in {"provider", "service", "receiver"}
    }
    for name in REQUIRED:
        if components.get(name) != "true":
            raise ValueError(f"Missing or disabled component: {name}")
    targets = [name for name in components if name.startswith(BLOCKED)]
    if len(targets) != 20:
        raise ValueError(f"Expected 20 telemetry components, found {len(targets)}")
    for name in targets:
        if components[name] != "false":
            raise ValueError(f"Active component: {name}")
    for node in app.iter("meta-data"):
        if node.get(NAME, "").startswith("com.google.firebase.components:com.google.firebase.crashlytics."):
            raise ValueError("Crashlytics registrar still present")
    flags = {node.get(NAME): node.get(ANDROID + "value") for node in app.findall("meta-data")}
    for key, value in {
        "firebase_analytics_collection_deactivated": "true",
        "firebase_messaging_auto_init_enabled": "false",
        "firebase_crashlytics_collection_enabled": "false",
        "firebase_performance_collection_deactivated": "true",
    }.items():
        if flags.get(key) != value:
            raise ValueError(f"Missing or invalid flag: {key}")
    permissions = {node.attrib[NAME] for node in root.findall("uses-permission")}
    if "android.permission.INTERNET" not in permissions:
        raise ValueError("Missing network access for local services")
    if any(name.endswith((".POST_NOTIFICATIONS", ".ACCESS_NOTIFICATION_POLICY", ".AD_ID",
                          ".BIND_GET_INSTALL_REFERRER_SERVICE", ".c2dm.permission.RECEIVE"))
           or "ACCESS_ADSERVICES_" in name for name in permissions):
        raise ValueError("Unexpected advertising or notification permission")


if __name__ == "__main__":
    check(ET.parse(sys.stdin.buffer).getroot())
    print("Global 252 privacy manifest OK")
