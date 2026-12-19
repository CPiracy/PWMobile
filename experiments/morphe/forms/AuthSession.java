package lab.pwm.dialog;

import android.content.Context;
import java.net.URL;
import java.security.cert.X509Certificate;
import java.util.Objects;
import lab.pwm.trust.FormTrust;

/** Manage one authenticated account and one independent candidate. Serialize calls on a network worker. */
public final class AuthSession {
    public enum Stage { TRUST, LOGIN, CODE, SIGNED_IN }
    public enum Notice { NONE, INVALID_LOGIN, INVALID_CODE, EXPIRED_CODE, EXPIRED_SESSION, PREVIOUS_LOGOUT_FAILED, STORAGE_FAILED }
    public record Step(Stage stage, Notice notice) {}
    public record Server(String origin, String name, boolean rememberServer) {}
    public record Account(Server server, String id) {}
    public record Trust(String origin, String previousFingerprint, String fingerprint) {}

    private record Selected(Server info, FormTrust.Proposal trust) {}
    private record Active(Selected server, String account, LessonApi api) {}
    private record Pending(String origin, boolean remember, FormTrust.Proposal trust, Trust fingerprints) {}

    private final ProfileStore store;
    private ProfileStore.Profile remembered;
    private Active active;
    private Selected selected;
    private Pending pending;
    private LessonApi candidate;
    private String account = "";
    private boolean rememberLogin;

    public AuthSession(Context context) {
        store = new ProfileStore(context.getApplicationContext());
    }

    /** Read the one saved profile and return its address only when automatic connection was selected. */
    public String restoreServer() throws Exception {
        remembered = store.load();
        return remembered != null && remembered.rememberServer() ? remembered.origin() : null;
    }

    public Account activeAccount() {
        return active == null ? null : new Account(active.server().info(), active.account());
    }

    public Server selectedServer() {
        return selected == null ? null : selected.info();
    }

    public Trust proposedTrust() {
        return pending == null ? null : pending.fingerprints();
    }

    public String draftAccount() {
        return account;
    }

    public boolean rememberLogin() {
        return rememberLogin;
    }

    /** Inspect TLS without making HTTP requests to an unconfirmed private root. */
    public Step selectServer(String address, boolean rememberServer) throws Exception {
        String origin = Rules.origin(address);
        if (origin == null) throw new IllegalArgumentException("Invalid HTTPS origin");
        cancelAttempt();
        X509Certificate known = knownRoot(origin);
        FormTrust.Proposal trust = FormTrust.inspect(new URL(origin), known);
        Trust fingerprints = new Trust(origin, known == null ? null : FormTrust.fingerprint(known),
                trust.root() == null ? null : FormTrust.fingerprint(trust.root()));
        pending = new Pending(origin, rememberServer, trust, fingerprints);
        return trust.needsApproval() ? step(Stage.TRUST) : confirmTrust();
    }

    private X509Certificate knownRoot(String origin) {
        if (active != null && active.server().info().origin().equals(origin)) return active.server().trust().root();
        if (remembered != null && remembered.origin().equals(origin)) return remembered.root();
        return null;
    }

    /** Proceed after the caller has confirmed the presented fingerprint, if approval was required. */
    public Step confirmTrust() throws Exception {
        Pending accepted = Objects.requireNonNull(pending);
        candidate = new LessonApi(accepted.origin(), accepted.trust().factory());
        selected = new Selected(new Server(accepted.origin(), candidate.serverName(), accepted.remember()),
                accepted.trust());
        pending = null;
        if (active == null && remembered != null && remembered.origin().equals(selected.info().origin())
                && Objects.equals(remembered.root(), selected.trust().root()) && remembered.renewal() != null) {
            account = remembered.account();
            rememberLogin = true;
            if (candidate.resume(remembered.renewal())) return complete();
            persist(profile(selected, null, null));
            return new Step(Stage.LOGIN, Notice.EXPIRED_SESSION);
        }
        if (active == null && (remembered == null || remembered.renewal() == null)) {
            persist(profile(selected, null, null));
        }
        account = "";
        rememberLogin = false;
        return step(Stage.LOGIN);
    }

    public void declineTrust() {
        pending = null;
    }

    /** Begin a new sign-in on the active server while retaining the current account. */
    public void changeAccount() {
        cancelAttempt();
        selected = Objects.requireNonNull(active).server();
    }

    /** Start a candidate session using the supplied credentials and the server's actual response. */
    public Step signIn(String accountId, String password, boolean remember) throws Exception {
        account = accountId;
        rememberLogin = remember;
        Selected target = Objects.requireNonNull(selected);
        candidate = new LessonApi(target.info().origin(), target.trust().factory());
        try {
            return candidate.login(accountId, password, remember) ? step(Stage.CODE) : complete();
        } catch (LessonApi.Refusal refused) {
            if (refused.status != 401) throw refused;
            return new Step(Stage.LOGIN, Notice.INVALID_LOGIN);
        }
    }

    public Step verifyCode(String value) throws Exception {
        try {
            return Objects.requireNonNull(candidate).confirmCode(value)
                    ? complete() : new Step(Stage.CODE, Notice.INVALID_CODE);
        } catch (LessonApi.Refusal refused) {
            if (refused.status != 401) throw refused;
            candidate = null;
            return new Step(Stage.LOGIN, Notice.EXPIRED_CODE);
        }
    }

    /** Discard a pending challenge. The previous active account is unaffected. */
    public void cancelCode() {
        candidate = null;
    }

    /** Discard all candidate state without changing the current account or stored profile. */
    public void cancelAttempt() {
        pending = null;
        selected = null;
        candidate = null;
        account = "";
        rememberLogin = false;
    }

    private void persist(ProfileStore.Profile profile) throws Exception {
        store.save(profile);
        remembered = profile;
    }

    private static ProfileStore.Profile profile(Selected server, String user, String renewal) {
        return new ProfileStore.Profile(server.info().origin(), server.info().rememberServer(), server.trust().root(),
                renewal == null ? null : user, renewal);
    }

    private Step complete() throws Exception {
        if (!candidate.signedIn()) throw new IllegalStateException("Missing authenticated session");
        try {
            persist(profile(selected, account, candidate.renewal()));
        } catch (Exception failure) {
            try {
                candidate.logout();
            } catch (Exception cleanup) {
                failure.addSuppressed(cleanup);
            }
            throw failure;
        }
        Active previous = active;
        active = new Active(selected, account, candidate);
        cancelAttempt();
        if (previous != null) {
            try {
                revoke(previous, false);
            } catch (Exception unavailable) {
                return new Step(Stage.SIGNED_IN, Notice.PREVIOUS_LOGOUT_FAILED);
            }
        }
        return step(Stage.SIGNED_IN);
    }

    private void revoke(Active session, boolean retainOnFailure) throws Exception {
        LessonApi api = session.api();
        try {
            api.logout();
        } catch (LessonApi.SessionRequired denied) {
            String renewal = api.renewal();
            if (renewal == null || !api.resume(renewal)) return;
            if (retainOnFailure) persist(profile(session.server(), session.account(), api.renewal()));
            api.logout();
        }
    }

    /** End the active account and return to the same server's sign-in form. */
    public Step signOut() throws Exception {
        Active previous = Objects.requireNonNull(active);
        revoke(previous, true);
        active = null;
        cancelAttempt();
        selected = previous.server();
        account = previous.account();
        try {
            persist(profile(selected, null, null));
            return step(Stage.LOGIN);
        } catch (Exception failure) {
            remembered = null;
            return new Step(Stage.LOGIN, Notice.STORAGE_FAILED);
        }
    }

    private static Step step(Stage stage) {
        return new Step(stage, Notice.NONE);
    }
}
