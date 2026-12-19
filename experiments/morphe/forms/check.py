"""Check the real HTTPS forms on a disposable Android emulator."""

import argparse
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path


class Forms:
    """Drive visible controls of the standalone lesson APK."""

    PACKAGE = "lab.pwm.forms"
    COMPONENT = PACKAGE + "/lab.pwm.dialog.FormsActivity"

    def __init__(self, adb, serial, profile, screenshots):
        """Check that the selected target is the disposable emulator.

        Args:
            adb: ADB executable.
            serial: Explicit emulator serial.
            profile: Expected AVD name.
            screenshots: Optional directory for PNG results.
        """
        self.adb = [adb, "-s", serial]
        self.screenshots = screenshots
        if self.command("shell", "getprop", "ro.kernel.qemu").strip() != "1":
            raise RuntimeError("The forms lesson requires an emulator")
        if self.command("emu", "avd", "name").splitlines()[0] != profile:
            raise RuntimeError("Unexpected emulator profile")
        if screenshots is not None:
            screenshots.mkdir(parents=True, exist_ok=True)

    def command(self, *args):
        """Run an ADB command and return its textual result.

        Args:
            *args: Command and arguments.

        Returns:
            Command output. Screens and input values stay inside the test.
        """
        return subprocess.check_output([*self.adb, *args], text=True, timeout=25)

    def find(self, label, kind="", timeout=15):
        """Wait for a visible control identified by its text or accessibility description.

        Args:
            label: Expected visible or accessibility label.
            kind: Optional Android class suffix.
            timeout: Maximum wait in seconds.

        Returns:
            Matching XML accessibility node.

        Raises:
            AssertionError: The requested control did not appear.
        """
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            self.command("shell", "uiautomator", "dump", "/sdcard/pwm-forms.xml")
            root = ET.fromstring(self.command("shell", "cat", "/sdcard/pwm-forms.xml"))
            for node in root.iter("node"):
                if label in {node.get("text"), node.get("content-desc")} and node.get("class").endswith(kind):
                    return node
        raise AssertionError(f"Missing control: {label}")

    def expect(self, label):
        """Check and report a visible label.

        Args:
            label: Expected text or accessibility label.
        """
        self.find(label)
        print("CHECK", label, flush=True)

    def tap(self, node):
        """Tap the center of an enabled visible control.

        Args:
            node: Accessibility node with screen bounds.
        """
        assert node.get("enabled") == "true", node.get("text") or node.get("content-desc")
        x1, y1, x2, y2 = map(int, re.findall(r"\d+", node.get("bounds")))
        self.command("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
        time.sleep(0.25)

    def click(self, label):
        """Tap a visible button.

        Args:
            label: Button caption.
        """
        self.tap(self.find(label, "Button"))

    def field(self, label, value):
        """Replace one editor's contents with a disposable example value.

        Args:
            label: Editor accessibility description.
            value: Value to enter.
        """
        node = self.find(label, "EditText")
        self.tap(node)
        self.command("shell", "input", "keyevent", "KEYCODE_MOVE_END")
        self.command("shell", "input", "keyevent", *["KEYCODE_DEL"] * max(1, len(node.get("text"))))
        self.command("shell", "input", "text", value)
        time.sleep(0.2)

    def close_keyboard(self):
        """Dismiss the input method if displayed."""
        if "mInputShown=true" in self.command("shell", "dumpsys", "input_method"):
            self.command("shell", "input", "keyevent", "KEYCODE_BACK")
            time.sleep(0.35)

    def choose(self, label, checked):
        """Set a visible checkbox.

        Args:
            label: Checkbox caption.
            checked: Desired state.
        """
        node = self.find(label, "CheckBox")
        if (node.get("checked") == "true") != checked:
            self.tap(node)

    def server(self, port, remember=True):
        """Connect to a local lesson server from the address form.

        Args:
            port: Forwarded HTTPS port.
            remember: Whether to remember the server.
        """
        self.field("Адрес сервера", f"127.0.0.1:{port}")
        self.close_keyboard()
        self.choose("Запомнить сервер", remember)
        self.click("Подключиться")

    def sign_in(self, account, password, remember=True):
        """Submit the credential form for a disposable account.

        Args:
            account: Fixture account ID.
            password: Fixture password.
            remember: Whether to save the authorized session.
        """
        self.field("Логин", account)
        self.field("Пароль", password)
        self.close_keyboard()
        self.choose("Запомнить вход", remember)
        self.click("Войти")

    def code(self, value):
        """Enter and submit a fixture's one-time code.

        Args:
            value: Six ASCII digits.
        """
        self.field("Код", value)
        self.close_keyboard()
        self.click("Подтвердить")

    def relaunch(self):
        """Restart only the standalone forms application."""
        self.command("shell", "am", "force-stop", self.PACKAGE)
        self.command("shell", "am", "start", "-W", "-n", self.COMPONENT)
        time.sleep(0.3)

    def capture(self, name):
        """Save the current screen if the results directory is requested.

        Args:
            name: Screenshot basename.
        """
        if self.screenshots is None:
            return
        with (self.screenshots / f"{name}.png").open("wb") as stream:
            subprocess.run([*self.adb, "exec-out", "screencap", "-p"], stdout=stream, check=True, timeout=15)


def exercise(forms, first_log, second_log):
    """Check first trust, both login factors, profile changes and session restoration.

    Args:
        forms: Active standalone forms driver.
        first_log: First fixture's status-only HTTP log.
        second_log: Second fixture's status-only HTTP log.
    """
    forms.relaunch()
    forms.expect("Выбор сервера")
    assert forms.find("Подключиться", "Button").get("enabled") == "false"
    forms.capture("01-server")
    forms.server(19545)
    forms.expect("Доверять этому серверу?")
    assert "GET /server" not in first_log.read_text()
    forms.capture("02-trust")
    forms.click("Отпечаток сертификата")
    forms.expect("SHA-256")
    forms.capture("03-fingerprint")
    forms.click("Назад")
    forms.click("Не доверять")
    forms.expect("Выбор сервера")
    assert "GET /server" not in first_log.read_text()
    forms.server(19545)
    forms.click("Доверять")
    forms.expect("Вход")
    forms.capture("04-login")
    forms.sign_in("alpha", "local-example-wrong")
    forms.expect("Неверный логин или пароль")
    forms.sign_in("alpha", "local-example-alpha")
    forms.expect("Вход выполнен")
    forms.expect("alpha")
    forms.click("Аккаунт")
    forms.capture("05-account")
    forms.click("Сменить аккаунт")
    forms.sign_in("beta", "local-example-wrong", remember=False)
    forms.expect("Неверный логин или пароль")
    forms.click("Закрыть")
    forms.expect("alpha")
    forms.click("Аккаунт")
    forms.click("Сменить аккаунт")
    forms.sign_in("second-factor", "local-example-code")
    forms.expect("Одноразовый код")
    forms.capture("06-code")
    forms.field("Код", "12345")
    forms.close_keyboard()
    assert forms.find("Подтвердить", "Button").get("enabled") == "false"
    forms.code("000000")
    forms.expect("Неверный одноразовый код")
    forms.code("287082")
    forms.expect("Вход выполнен")
    forms.expect("second-factor")
    forms.click("Аккаунт")
    forms.click("Сменить сервер")
    forms.server(19546)
    forms.expect("Доверять этому серверу?")
    assert "GET /server" not in second_log.read_text()
    forms.click("Закрыть")
    forms.expect("second-factor")
    forms.click("Аккаунт")
    forms.click("Сменить сервер")
    forms.server(19546)
    forms.click("Доверять")
    forms.expect("Forms Beta")
    forms.sign_in("beta", "local-example-beta")
    forms.expect("Вход выполнен")
    forms.expect("beta")
    forms.relaunch()
    forms.expect("Вход выполнен")
    forms.expect("beta")
    assert "POST /session/refresh 200" in second_log.read_text()
    forms.click("Аккаунт")
    forms.click("Выйти")
    forms.expect("Вход")
    assert "DELETE /session 204" in second_log.read_text()
    renewals = second_log.read_text().count("POST /session/refresh")
    forms.relaunch()
    forms.expect("Вход")
    assert second_log.read_text().count("POST /session/refresh") == renewals
    forms.sign_in("beta", "local-example-beta")
    forms.expect("Вход выполнен")
    assert "/session/ticket" not in first_log.read_text() + second_log.read_text()
    print("PASS first trust, password, code, both switches, resume and logout", flush=True)


def rotation(forms, log):
    """Check explicit trust renewal after replacing the second fixture's root.

    Args:
        forms: Driver after the main exercise and a server certificate replacement.
        log: Replacement fixture's initially empty status-only HTTP log.
    """
    forms.relaunch()
    forms.expect("Снова доверять серверу?")
    forms.capture("07-new-root")
    forms.click("Старый отпечаток")
    forms.expect("SHA-256")
    forms.click("Назад")
    forms.click("Новый отпечаток")
    forms.expect("SHA-256")
    forms.click("Назад")
    assert "GET /server" not in log.read_text()
    forms.click("Не доверять")
    forms.expect("Выбор сервера")
    assert "GET /server" not in log.read_text()
    forms.server(19546)
    forms.click("Доверять снова")
    forms.expect("Вход")
    assert "GET /server 200" in log.read_text()
    assert "POST /session/refresh" not in log.read_text()
    forms.sign_in("alpha", "local-example-alpha", remember=False)
    forms.expect("Вход выполнен")
    forms.expect("alpha")
    forms.click("Аккаунт")
    forms.click("Сменить сервер")
    forms.server(19546, remember=False)
    forms.expect("Вход")
    forms.sign_in("beta", "local-example-beta", remember=False)
    forms.expect("Вход выполнен")
    requests = log.read_text()
    forms.relaunch()
    forms.expect("Выбор сервера")
    assert log.read_text() == requests
    print("PASS changed root, refusal, fresh sign-in and unremembered restart", flush=True)


def failures(forms, log):
    """Check address errors and preserve the active account during a lost connection.

    Args:
        forms: Driver after the unremembered restart of the rotation exercise.
        log: Active replacement fixture's status-only HTTP log.
    """
    forms.expect("Выбор сервера")
    forms.field("Адрес сервера", "http://127.0.0.1:19546")
    forms.close_keyboard()
    forms.click("Подключиться")
    forms.expect("Введите корректный HTTPS-адрес")
    forms.server(19547, remember=False)
    forms.expect("Не удалось подключиться к серверу")
    before = log.read_text()
    forms.field("Адрес сервера", "localhost:19546")
    forms.close_keyboard()
    forms.click("Подключиться")
    forms.expect("Не удалось проверить сертификат сервера")
    assert before == log.read_text()

    forms.server(19546, remember=False)
    forms.expect("Вход")
    forms.sign_in("beta", "local-example-beta", remember=False)
    forms.expect("Вход выполнен")
    forms.click("Аккаунт")
    forms.click("Сменить аккаунт")
    forms.command("reverse", "--remove", "tcp:19546")
    try:
        forms.sign_in("alpha", "local-example-alpha", remember=False)
        forms.expect("Не удалось подключиться к серверу")
    finally:
        forms.command("reverse", "--no-rebind", "tcp:19546", "tcp:19546")
    forms.click("Закрыть")
    forms.expect("beta")
    forms.click("Аккаунт")
    forms.click("Выйти")
    forms.expect("Вход")
    print("PASS address errors, wrong certificate name and loss of connection during account change", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--profile", default="PwmForms")
    parser.add_argument("--first-log", type=Path)
    parser.add_argument("--second-log", required=True, type=Path)
    parser.add_argument("--screenshots", type=Path)
    stages = parser.add_mutually_exclusive_group()
    stages.add_argument("--rotation", action="store_true", help="test after replacing the second server certificate")
    stages.add_argument("--failures", action="store_true", help="test address and network failures after rotation")
    args = parser.parse_args()
    driver = Forms(args.adb, args.serial, args.profile, args.screenshots)
    if args.rotation:
        rotation(driver, args.second_log)
    elif args.failures:
        failures(driver, args.second_log)
    else:
        if args.first_log is None:
            parser.error("--first-log is required")
        exercise(driver, args.first_log, args.second_log)
