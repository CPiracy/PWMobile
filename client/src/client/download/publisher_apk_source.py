"""Share storefront retrieval between direct APK sources."""

from abc import ABC, abstractmethod
from urllib import request

from .apk_download_error import ApkDownloadError
from .publisher_page import PublisherPage


class PublisherApkSource(ABC):
    """Prepare an archive request from a public publisher storefront.

    Storefronts share the same HTML fetch. Each source reads its own
    published metadata and supplies any archive-specific headers.

    Attributes:
        page_url: Public storefront URL.
        store: Publisher name shown in errors.
    """

    page_url: str
    store: str

    def apk_request(self) -> request.Request:
        """Get the request for the APK currently advertised by the store.

        Publishers replace download URLs independently of the tool. Resolve
        the link from the current storefront on every download.

        Returns:
            HTTPS request containing the publisher's required headers.

        Raises:
            ApkDownloadError: If the page does not identify a usable link.
            urllib.error.URLError: If the storefront request fails.
            json.JSONDecodeError: If embedded storefront JSON is invalid.
            KeyError: If required storefront metadata is missing.
            IndexError: If the expected storefront item is missing.
        """
        with request.urlopen(self.page_url, timeout=15) as response:
            page = PublisherPage(response.read().decode("utf-8-sig"))
        source = self._request_from(page)
        if source is None:
            raise ApkDownloadError(
                f"Could not find an official {self.store} APK link. Try --adb."
            )
        return source

    @abstractmethod
    def _request_from(self, page: PublisherPage) -> request.Request | None:
        """Read the archive request from a parsed publisher page.

        Args:
            page: Parsed storefront HTML and embedded metadata.

        Returns:
            The APK request if the publisher identifies a usable link.
        """
