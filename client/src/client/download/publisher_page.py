"""Parse links and storefront metadata from publisher HTML."""

from html.parser import HTMLParser


class PublisherPage(HTMLParser):
    """Read APK links and structured storefront data from publisher HTML."""

    def __init__(self, content: str) -> None:
        """Collect the information needed to resolve a publisher link.

        Both stores return HTML. Collect anchor attributes and the embedded
        Tencent JSON using the same standard HTML parser.

        Args:
            content: Complete HTML document from the publisher.
        """
        super().__init__()
        self.links: list[str] = []
        self.metadata = ""
        self._in_metadata = False
        self.feed(content)
        self.close()

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        """Record links and recognize the Tencent metadata element.

        Args:
            tag: Parsed HTML tag name.
            attrs: Decoded HTML attributes supplied by the parser.
        """
        attributes = dict(attrs)
        if tag == "a" and (link := attributes.get("href")):
            self.links.append(link)
        if tag == "script":
            self._in_metadata = attributes.get("id") == "__NEXT_DATA__"

    def handle_data(self, data: str) -> None:
        """Collect text while reading the publisher's JSON script.

        Args:
            data: Text supplied by the parser.
        """
        if self._in_metadata:
            self.metadata += data

    def handle_endtag(self, tag: str) -> None:
        """End metadata collection when the script closes.

        Args:
            tag: Parsed HTML tag name.
        """
        if tag == "script":
            self._in_metadata = False
