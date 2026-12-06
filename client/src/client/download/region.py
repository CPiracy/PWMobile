"""Define the available distribution channels and Android packages."""

from enum import StrEnum

PACKAGES = {
    "global": ("com.pwrd.pwm", "Google Play"),
    "ru": ("com.pwrd.pwmru", "INFIPLAY"),
    "cn": ("com.tencent.wmsj", "Tencent MyApp"),
}


class Region(StrEnum):
    """Identify the client distribution channel."""

    GLOBAL = "global"
    RU = "ru"
    CN = "cn"
