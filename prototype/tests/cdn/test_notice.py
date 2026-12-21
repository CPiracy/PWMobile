"""Exercise author-configured notice responses from the installed server."""

from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from pwm.config.documents import ConfigFiles

NOTICE = "/1799/res_zs/notice_{}/Android_Notice/Android_Notice.txt"
LOCALIZED = """
[server.notice]
mode = "localized"
[server.notice.translations.EN]
title = "Town hall"
body = "Server news."
[server.notice.translations.FR]
title = "Événement"
body = "À bientôt !"
[server.notice.translations.ES]
title = "Noticias"
body = "¡Bienvenidos!"
[server.notice.translations.PT]
title = "Notícias"
body = "Olá!"
[server.notice.translations.GER]
title = "Nachrichten"
body = "Grüße!"
[server.notice.translations.KR]
title = "공지"
body = "환영합니다!"
[server.notice.translations.CN]
title = "公告"
body = "欢迎！"
"""


@pytest.mark.parametrize("mode", ["static", "localized", "no-content"])
def test_notice_from_toml(tmp_path, installed_world, mode):
    """Serve the selected translation, suppress it explicitly, or preserve static files.

    Args:
        tmp_path: Temporary document and asset directory.
        installed_world: Launch the installed server for HTTP checks.
        mode: Static, localized or empty response configuration.
    """
    assets = tmp_path / "assets"
    assets.mkdir()
    for locale in ("EN", "FR", "GER", "ES", "PT", "CN", "KR", "ZZ"):
        path = assets / NOTICE.format(locale).lstrip("/")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"old notice")
    (assets / "version.txt").write_bytes(b"1")
    config = tmp_path / "world.toml"
    options = {
        "static": "",
        "localized": LOCALIZED,
        "no-content": '\n[server.notice]\nmode = "no-content"\n',
    }[mode]
    config.write_text(
        '[server]\ndatabase="data.db"\napi_port=0\ncdn_port=0\ncdn_root="assets"\nallow_registration=true\n' + options,
        encoding="utf-8",
    )
    with installed_world([config], listeners=2) as (cdn, _):
        for locale, message in (
            ("EN", "<TextArea>Town hall^-1^-1^Server news.\r\n</TextArea>"),
            ("FR", "<TextArea>Événement^-1^-1^À bientôt !\r\n</TextArea>"),
            ("ES", "<TextArea>Noticias^-1^-1^¡Bienvenidos!\r\n</TextArea>"),
            ("PT", "<TextArea>Notícias^-1^-1^Olá!\r\n</TextArea>"),
            ("GER", "<TextArea>Nachrichten^-1^-1^Grüße!\r\n</TextArea>"),
            ("KR", "<TextArea>공지^-1^-1^환영합니다!\r\n</TextArea>"),
            ("CN", "<TextArea>公告^-1^-1^欢迎！\r\n</TextArea>"),
        ):
            url = cdn + NOTICE.format(locale)
            expected = message.encode() if mode == "localized" else b"old notice"
            with urlopen(url, timeout=5) as response:
                assert response.headers["Cache-Control"] == "no-store"
                if mode == "no-content":
                    assert response.status == 204 and response.read() == b""
                    assert response.headers["Content-Length"] is None
                else:
                    assert response.status == 200 and response.read() == expected
                    assert int(response.headers["Content-Length"]) == len(expected)
                    if mode == "localized":
                        assert response.headers["Content-Type"] == "text/plain; charset=utf-8"
            with urlopen(Request(url, method="HEAD", headers={"Range": "bytes=0-4"}), timeout=5) as response:
                assert response.read() == b""
                assert response.headers["Cache-Control"] == "no-store"
                if mode == "no-content":
                    assert response.status == 204
                else:
                    assert response.status == 200
                    assert int(response.headers["Content-Length"]) == len(expected)
            if mode == "no-content":
                with urlopen(Request(url, headers={"Range": "bytes=2-5"}), timeout=5) as response:
                    assert response.status == 204 and response.read() == b""
                    assert response.headers["Content-Range"] is None
            else:
                start, stop = (10, 14) if mode == "localized" else (2, 6)
                with urlopen(Request(url, headers={"Range": f"bytes={start}-{stop - 1}"}), timeout=5) as response:
                    assert response.headers["Cache-Control"] == "no-store"
                    assert response.status == 206 and response.read() == expected[start:stop]
                    assert response.headers["Content-Range"] == f"bytes {start}-{stop - 1}/{len(expected)}"
                    assert int(response.headers["Content-Length"]) == len(expected[start:stop])
                with pytest.raises(HTTPError) as failure:
                    urlopen(Request(url, headers={"Range": f"bytes={len(expected)}-"}), timeout=5)
                assert failure.value.code == 416
                assert failure.value.headers["Cache-Control"] == "no-store"
        url = cdn + NOTICE.format("ZZ")
        if mode == "localized":
            for method in ("GET", "HEAD"):
                with pytest.raises(HTTPError) as failure:
                    urlopen(Request(url, method=method), timeout=5)
                assert failure.value.code == 404
                assert failure.value.headers["Cache-Control"] == "no-store"
        else:
            with urlopen(url, timeout=5) as response:
                assert response.status == (200 if mode == "static" else 204)
        with urlopen(f"{cdn}/version.txt", timeout=5) as response:
            assert response.read() == b"1"
            assert response.headers["Cache-Control"] is None


@pytest.mark.parametrize(
    "section",
    [
        '[server.notice]\nmode = "invalid"',
        '[server.notice]\nmode = "localized"',
        LOCALIZED.replace('"localized"', '"no-content"'),
        LOCALIZED.replace("translations.FR", 'translations."../FR"'),
        LOCALIZED.replace("Town hall", "<b>Town hall</b>"),
        LOCALIZED.replace("Server news.", "Server^news."),
        LOCALIZED.replace("Server news.", r"Server\r\nnews."),
        LOCALIZED.replace("Town hall", ""),
        LOCALIZED.replace("Server news.", "&#94;"),
    ],
)
def test_notice_rejects_ambiguous_config(tmp_path, section):
    """Reject malformed text and mappings at configuration load time."""
    path = tmp_path / "invalid.toml"
    path.write_text(section, encoding="utf-8")
    with pytest.raises(ValueError, match="notice"):
        ConfigFiles.load([path])


def test_standalone_notice_config(tmp_path, monkeypatch):
    """Use the same translations with an independently launched resource server."""
    import sys
    from unittest.mock import patch

    import serve_resources

    config = tmp_path / "notice.toml"
    config.write_text(LOCALIZED, encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["serve_resources", "--host", "localhost", "--mount", "/", str(tmp_path), "--notice-config", str(config)],
    )
    with patch.object(serve_resources, "ResourceServer") as server:
        server.return_value.__enter__.return_value.server_port = 0
        serve_resources.main()
    assert server.call_args.kwargs["notice"].translations["FR"].title == "Événement"
