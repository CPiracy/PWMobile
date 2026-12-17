package lab.pwm.dialog;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.os.Bundle;
import com.unity3d.player.UnityPlayer;

/** Offline Unity navigation fixture with two fixed examples and no credential input. */
public final class World extends com.wanmei.pwim.UnityPlayerActivity {
    private static final String PREFIX = "pwmlocal252://";
    private final Flow f = new Flow();
    private static final String OLD = "39A6BC5721938410FEDC9B253D608FAC135754319BEFC9A2392DFB67AA27E910";
    private static final String NEW = "42D1637B935F4096B258A01DFC25A31C6BED490A63BCF55A752106D3147F08BA";

    @Override public void startActivityForResult(Intent intent, int code, Bundle options) {
        String uri = intent.getDataString();
        if (Intent.ACTION_VIEW.equals(intent.getAction()) && uri != null && uri.startsWith(PREFIX)) {
            runOnUiThread(() -> dispatch(uri.substring(PREFIX.length())));
            return;
        }
        super.startActivityForResult(intent, code, options);
    }

    private void dispatch(String action) {
        switch (action) {
            case "back" -> f.back();
            case "connect" -> {
                if (f.page == Flow.Page.PRINT) {
                    getSystemService(ClipboardManager.class).setPrimaryClip(
                        ClipData.newPlainText("SHA-256", f.index == 0 ? OLD : NEW));
                } else f.next();
            }
            case "close" -> f.close();
            case "remember" -> f.toggle();
            case "sample" -> f.fail();
            case "old" -> f.openPrint(0);
            case "new" -> f.openPrint(1);
        }
        show();
    }

    @Override public void onBackPressed() {
        if (f.page == Flow.Page.MENU) return;
        f.back();
        show();
    }

    private static String link(String name, String text) {
        return "[url=" + PREFIX + name + "]" + text + "[/url]";
    }

    private static void text(String target, String value) {
        UnityPlayer.UnitySendMessage("Lesson" + target, "set_text", value);
    }

    private static void visible(int id, boolean enabled) {
        UnityPlayer.UnitySendMessage("Lesson" + (enabled ? "On" : "Off") + id, "OnClick", "");
    }

    private void show() {
        String title = "", ok = "", back = "Назад";
        String[] digest = {"", "", "", ""};
        String[] row = {"", "", "", "", ""};
        boolean field = false, second = false, tick = false;
        String error = f.error == null ? "" : "[CC2020]" + f.error + "[-]";
        String address = f.address();
        switch (f.page) {
            case SERVER -> {
                title = "Выбор сервера"; ok = "Подключиться";
                row[0] = error;
                row[1] = link("sample", f.error == null ? address : "unavailable.invalid");
                row[3] = link("remember", "Запомнить сервер");
                field = tick = true;
            }
            case TRUST -> {
                title = f.changingServer ? "Снова доверять серверу?" : "Доверять этому серверу?";
                ok = f.changingServer ? "Доверять снова" : "Доверять"; back = "Не доверять";
                row[0] = address;
                row[1] = f.changingServer ? "[cc2020]Отпечаток сервера изменился[-]" : "";
                row[2] = link("old", (f.changingServer ? "Старый" : "Отпечаток") + ": 39A6BC57…AA27E910");
                if (f.changingServer) row[3] = link("new", "Новый: 42D1637B…147F08BA");
                row[4] = "Сверьте отпечаток с администратором";
                second = true;
            }
            case PRINT -> {
                title = "SHA-256"; ok = "Копировать";
                String hex = f.index == 0 ? OLD : NEW;
                for (int j=0;j<4;j++) digest[j] = hex.substring(16*j,16*j+16).replaceAll("(..)(?!$)", "$1 ");
            }
            case LOGIN -> {
                title = "Вход"; ok = "Войти";
                if (f.error == null) row[0] = address;
                row[1] = link("sample", f.candidate());
                row[2] = link("sample", "••••••••");
                row[3] = link("remember", "Сохранить логин и пароль");
                field = second = tick = true;
            }
            case CODE -> {
                title = "Одноразовый код"; ok = "Подтвердить";
                row[0] = "Введите код из приложения-аутентификатора";
                row[1] = link("sample", f.error == null ? "123456" : "000000");
                row[2] = error; field = true;
            }
            case MENU -> {
                title = "Учебный стенд"; ok = "Аккаунт";
                row[1] = f.account; row[2] = f.server.endsWith("19545") ? "Offline Lab" : "Offline Lab 2";
            }
            case ACCOUNT -> {
                title = "Аккаунт"; ok = "Сменить аккаунт"; back = "Сменить сервер";
                row[1] = f.server.endsWith("19545") ? "Offline Lab" : "Offline Lab 2"; row[2] = address; row[3] = f.account;
            }
        }
        boolean single = f.page == Flow.Page.MENU || f.page == Flow.Page.SERVER && !f.canClose();
        visible(2700,!single);
        boolean twoPrints = f.page == Flow.Page.TRUST && f.changingServer;
        visible(2540,twoPrints); visible(2550,twoPrints);
        visible(2710,f.page == Flow.Page.PRINT); visible(2720,f.page == Flow.Page.PRINT);
        boolean loginError = f.page == Flow.Page.LOGIN && f.error != null;
        text("Host", loginError ? address : "");
        text("Error", loginError ? error : "");
        visible(1036,!single); visible(1037,!single);
        visible(2320,single); visible(2330,single);
        visible(2340,f.canClose()); visible(2350,f.canClose());
        visible(2500,field); visible(2510,field); visible(2520,second); visible(2530,second);
        visible(2600,tick); visible(2610,tick && f.remembered());
        for (int j=0;j<digest.length;j++) text("Hex"+j,digest[j]);
        text("Title", title);
        text("Single",link("connect",ok));
        text("Next",link("connect",ok));
        text("Back",link("back",back));
        for (int i=0;i<row.length;i++) text("Row"+i,row[i]);
    }
}
