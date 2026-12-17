package lab.pwm.dialog;

public class FlowTest {
    private static Flow loggedIn() {
        Flow f = new Flow();
        assert !f.canClose();
        f.next();
        f.openPrint(0);
        f.back();
        assert f.page == Flow.Page.TRUST && !f.canClose();
        f.next();
        f.next();
        f.next();
        assert f.page == Flow.Page.MENU;
        f.next();
        return f;
    }

    public static void main(String[] args) {
        Flow first = new Flow();
        first.toggle();
        first.next();
        first.next();
        assert !first.remembered();
        first.toggle();
        first.next();
        first.back();
        assert first.remembered();
        first.toggle();
        first.back();
        assert first.remembered() : "Возврат сбросил галочку сервера";
        Flow f = loggedIn();
        f.next();
        f.back();
        assert f.page == Flow.Page.ACCOUNT;
        f.back();
        f.back();
        assert f.page == Flow.Page.ACCOUNT;
        f.back();
        f.next();
        f.openPrint(1);
        f.close();
        assert f.page == Flow.Page.MENU && f.account.equals("Лира");
        f.next();
        f.next();
        f.next();
        f.fail();
        assert f.account.equals("Лира");
        f.next();
        assert f.account.equals("Астра");
        for (int step=0;step<5;step++) {
            f = loggedIn();
            if (step > 0) f.back();
            for (int n=1;n<step;n++) f.next();
            assert f.canClose();
            f.fail();
            f.close();
            assert f.page == Flow.Page.MENU && f.account.equals("Лира");
        }
        f = loggedIn();
        f.back();
        f.next();
        f.next();
        f.back();
        assert f.page == Flow.Page.SERVER;
        String old = f.server;
        String address = f.address();
        assert !old.equals(address);
        f.next();
        f.next();
        f.next();
        f.fail();
        assert old.equals(f.server);
        f.next();
        assert address.equals(f.server);
        f.next();
        f.back();
        f.close();
        assert address.equals(f.address());
    }
}
