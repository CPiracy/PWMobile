package lab.pwm.dialog;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.os.Bundle;
import com.unity3d.player.UnityPlayer;

/** Offline Unity navigation fixture with fixed local examples. */
public final class World extends com.wanmei.pwim.UnityPlayerActivity {
    private Inputs inputs;
    private static final String PREFIX = "pwmlocal252://";
    private final Flow f = new Flow();
    private static final String OLD = "39A6BC5721938410FEDC9B253D608FAC135754319BEFC9A2392DFB67AA27E910";
    private static final String NEW = "42D1637B935F4096B258A01DFC25A31C6BED490A63BCF55A752106D3147F08BA";

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        inputs = new Inputs(this);
    }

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
                if (!inputs.ready()) return;
                if ((f.page == Flow.Page.SERVER && !inputs.matchesServer(f.address()))
                        || (f.page == Flow.Page.LOGIN && !inputs.matchesLogin())
                        || (f.page == Flow.Page.CODE && !inputs.matchesCode())) {
                    f.fail();
                } else if (f.page == Flow.Page.PRINT) {
                    getSystemService(ClipboardManager.class).setPrimaryClip(
                        ClipData.newPlainText("SHA-256", f.index == 0 ? OLD : NEW));
                } else f.next();
            }
            case "close" -> f.close();
            case "remember" -> f.toggle();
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
        String[] row = {};
        int page = 0;
        String error = f.error == null ? "" : "[CC2020]" + f.error + "[-]";
        String address = f.address();
        String name = address.endsWith("19545") ? "Offline Lab" : "Offline Lab 2";
        switch (f.page) {
            case SERVER -> {
                title="Выбор сервера"; ok="Подключиться";
                page=f.error==null?0:1;
                row=new String[]{error," ",link("remember","Запомнить сервер")};
            }
            case TRUST -> {
                title=f.changingServer?"Снова доверять серверу?":"Доверять этому серверу?";
                ok=f.changingServer?"Доверять снова":"Доверять"; back="Не доверять";
                page=f.changingServer?3:2;
                row=new String[]{f.changingServer?"[cc2020]Отпечаток сервера изменился[-]":address,
                    link("old",(f.changingServer?"Старый":"Отпечаток")+": 39A6BC57…AA27E910"),
                    f.changingServer?link("new","Новый: 42D1637B…147F08BA"):"",
                    "Сверьте отпечаток с администратором"};
            }
            case PRINT -> {
                page=10; title="SHA-256";ok="Копировать";
                String hex=f.index==0?OLD:NEW;
                for(int j=0;j<4;j++)digest[j]=hex.substring(16*j,16*j+16).replaceAll("(..)(?!$)", "$1 ");
            }
            case LOGIN -> {
                title="Вход";ok="Войти";page=f.error==null?4:5;
                row=new String[]{error.isEmpty()?name:error," "," ",link("remember","Запомнить вход")};
            }
            case CODE -> {
                title="Одноразовый код";ok="Подтвердить";page=f.error==null?6:7;
                row=new String[]{"Введите код из приложения-аутентификатора"," ",error};
            }
            case MENU -> {
                title="Учебный стенд";ok="Аккаунт";page=8;row=new String[]{f.account,name};
            }
            case ACCOUNT -> {
                title="Аккаунт";ok="Сменить аккаунт";back="Сменить сервер";page=9;
                row=new String[]{name,address,f.account};
            }
        }
        for(int i=0;i<11;i++)visible(3000+i*2,i==page);
        int j=0;
        for(String value:row)if(!value.isEmpty())text("G"+page+"R"+j++,value);
        if(page==10) for(int k=0;k<4;k++)text("Hex"+k,digest[k]);
        if(page==0||page==1||page==4||page==5)visible(5010+page*400+(j-1)*70,f.remembered());
        boolean single = f.page == Flow.Page.MENU || f.page == Flow.Page.SERVER && !f.canClose();
        visible(2700,!single && f.page != Flow.Page.ACCOUNT);
        visible(2710,f.page == Flow.Page.ACCOUNT);
        visible(1036,!single); visible(1037,!single);
        visible(2320,single); visible(2330,single);
        visible(2340,f.canClose()); visible(2350,f.canClose());
        text("Title", title);
        inputs.show(page, single, ok);
        text("Back",link("back",back));
    }
}
