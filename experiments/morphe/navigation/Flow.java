package lab.pwm.dialog;

final class Flow {
    enum Page { SERVER, TRUST, PRINT, LOGIN, CODE, MENU, ACCOUNT }
    Page page = Page.SERVER;
    String account, error;
    boolean changingServer, rememberServer, rememberLogin;
    String server = "127.0.0.1:19545";

    String address() {
        if (!changingServer) return server;
        return server.endsWith("19545") ? "127.0.0.1:19546" : "127.0.0.1:19545";
    }

    boolean remembered() {
        return page == Page.SERVER ? rememberServer : rememberLogin;
    }

    void toggle() {
        if (page == Page.SERVER) rememberServer = !rememberServer;
        if (page == Page.LOGIN) rememberLogin = !rememberLogin;
    }
    int index;

    boolean canClose() { return account != null && page != Page.MENU; }

    void openPrint(int index) {
        this.index = index;
        page = Page.PRINT;
    }

    void close() {
        if (canClose()) {
            error = null;
            changingServer = false;
            page = Page.MENU;
        }
    }

    void fail() {
        error = switch (page) {
            case SERVER -> "Сервер не найден";
            case LOGIN -> "Неверный логин или пароль";
            case CODE -> "Неверный одноразовый код";
            default -> null;
        };
    }

    void back() {
        error = null;
        page = switch (page) {
            case ACCOUNT -> {
                changingServer = true;
                yield Page.SERVER;
            }
            case SERVER -> {
                changingServer = false;
                yield canClose() ? Page.ACCOUNT : Page.SERVER;
            }
            case TRUST -> Page.SERVER;
            case PRINT -> Page.TRUST;
            case LOGIN -> changingServer || account == null ? Page.SERVER : Page.ACCOUNT;
            case CODE -> Page.LOGIN;
            case MENU -> Page.MENU;
        };
    }

    String candidate() { return "Лира".equals(account) ? "Астра" : "Лира"; }

    void next() {
        error = null;
        page = switch (page) {
            case SERVER -> Page.TRUST;
            case TRUST, ACCOUNT -> {
                if (page == Page.ACCOUNT) changingServer = false;
                rememberLogin = false;
                yield Page.LOGIN;
            }
            case LOGIN -> Page.CODE;
            case CODE -> {
                server = address();
                changingServer = false;
                account = candidate();
                yield Page.MENU;
            }
            case MENU -> Page.ACCOUNT;
            case PRINT -> Page.PRINT;
        };
    }
}
