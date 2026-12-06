"""Resolve the current original APK from INFIPLAY."""

from urllib import request
from urllib.parse import urlsplit

from .publisher_apk_source import PublisherApkSource
from .publisher_page import PublisherPage
from .region import PACKAGES

_INFIPLAY_PAGE = "https://pwm.infiplay.com/"
_INFIPLAY_DOWNLOADS = "https://cdn.infiplay.com/pwm/build/"


class InfiplayApkSource(PublisherApkSource):
    """Read the unambiguous APK link published by INFIPLAY."""

    page_url = _INFIPLAY_PAGE
    store = PACKAGES["ru"][1]

    def _request_from(self, page: PublisherPage) -> request.Request | None:
        """Select the APK URL from INFIPLAY's download anchors.

        The publisher repeats the same link throughout the page. Count
        distinct archive URLs to verify that the release is unambiguous.

        Args:
            page: Parsed INFIPLAY storefront.

        Returns:
            A request for the unique publisher archive link, if present.
        """
        links = {
            link
            for link in page.links
            if link.startswith(_INFIPLAY_DOWNLOADS)
            and urlsplit(link).path.endswith(".apk")
        }
        return request.Request(links.pop()) if len(links) == 1 else None
