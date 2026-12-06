"""Resolve the current original APK from Tencent MyApp."""

import json
from urllib import request
from urllib.parse import urlsplit, urlunsplit

from .publisher_apk_source import PublisherApkSource
from .publisher_page import PublisherPage
from .region import PACKAGES

_TENCENT_PAGE = f"https://sj.qq.com/appdetail/{PACKAGES['cn'][0]}"


class TencentApkSource(PublisherApkSource):
    """Read the APK link and request options published by Tencent MyApp."""

    page_url = _TENCENT_PAGE
    store = PACKAGES["cn"][1]

    def _request_from(self, page: PublisherPage) -> request.Request | None:
        """Read the current package link from Tencent's embedded JSON.

        The archive host returns HTML to the default HTTP client. A browser
        User-Agent yields the APK on the corresponding HTTPS URL.

        Args:
            page: Parsed Tencent storefront.

        Returns:
            HTTPS archive request for the expected package, if present.

        Raises:
            json.JSONDecodeError: If the embedded metadata is invalid JSON.
            KeyError: If a required metadata field is missing.
            IndexError: If the expected storefront item is missing.
        """
        if not page.metadata:
            return None
        response = json.loads(page.metadata)["props"]["pageProps"][
            "dynamicCardResponse"
        ]
        app = response["data"]["components"][1]["data"]["itemData"][0]
        source = urlsplit(app["download_url"])
        if (
            app["pkg_name"] == PACKAGES["cn"][0]
            and source.scheme in {"http", "https"}
            and source.netloc in {"imtt.dd.qq.com", "imtt2.dd.qq.com"}
            and source.path.endswith(".apk")
        ):
            url = urlunsplit(
                ("https", source.netloc, source.path, source.query, "")
            )
            return request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        return None
