package lab.pwm.dialog;
import android.app.Instrumentation;
import android.os.Bundle;
import java.util.concurrent.*;
import java.util.List;
import java.io.IOException;
import org.json.JSONObject;

public class Probe extends Instrumentation {
    private String phase = "start";
    private Bundle args;
    public void onCreate(Bundle b) { args=b; start(); }
    private void onLogin(String ticket) throws Exception {
        try (LessonGame game=LessonGame.enter(ticket)) {
            if (!game.roles().equals(List.of(new LessonMessages.Role(1,"LumenFox"),
                    new LessonMessages.Role(2,"AsterOwl")))) throw new AssertionError();
        }
    }
    private void runTest() throws Exception {
        LessonApi api=new LessonApi();
        phase="https";
        if (!"Offline Lab".equals(api.serverName())) throw new AssertionError();
        phase="invalid";
        api.login(false,true);
        if(api.signedIn()) throw new AssertionError();
        phase="login";
        boolean otp="totp".equals(args.getString("mode"));
        boolean callback="event".equals(args.getString("route"));
        CompletableFuture<String> ready=new CompletableFuture<>();
        ExecutorService worker=Executors.newSingleThreadExecutor();
        AuthAdapter adapter=new AuthAdapter(()->worker.execute(()->{
            try {
                if(api.login(true,false)!=otp) throw new AssertionError();
                if(otp) {
                    if(api.signedIn()) throw new AssertionError();
                    api.code(LessonApi.Sample.INVALID);
                    if(api.signedIn()) throw new AssertionError();
                    api.code(LessonApi.Sample.FIRST);
                }
                if(!api.signedIn()) throw new AssertionError();
                ready.complete(api.ticket());
            } catch(Throwable e){ready.completeExceptionally(e);}
        }),()->{try{api.logout();}catch(Exception e){throw new RuntimeException(e);}},()->{throw new AssertionError();});
        try {
            adapter.doLogin();
            String ticket=ready.get(15,TimeUnit.SECONDS);
            phase="roster";
            if(callback) {
                String event=new JSONObject().put("result",ticket).toString();
                onLogin(new JSONObject(event).getString("result"));
            } else {
                try(LessonGame game=LessonGame.enter(ticket)) {
                    if(game.roles().size()!=2)throw new AssertionError();
                }
            }
            phase="logout";
            adapter.doLogout();
            if(api.signedIn())throw new AssertionError();
        } finally {worker.shutdownNow();}
    }
    public void onStart(){
        Bundle out=new Bundle();
        try {runTest(); out.putString("result","PASS invalid rejected, login, roster=2, logout");finish(-1,out);}
        catch(Throwable e){while(e.getCause()!=null)e=e.getCause();out.putString("result","FAIL "+phase+" "+e.getClass().getName());finish(1,out);}
    }
}
