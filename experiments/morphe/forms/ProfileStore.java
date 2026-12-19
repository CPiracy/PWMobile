package lab.pwm.dialog;

import android.content.Context;
import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.IOException;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.Base64;
import org.json.JSONObject;

/** Keeps one atomic, authenticated record containing trust and the optional remembered sign-in. */
final class ProfileStore {
    record Profile(String origin, boolean rememberServer, X509Certificate root, String account, String renewal) {}

    private final Renewal file;

    ProfileStore(Context context) {
        file = new Renewal(context, new File(context.getNoBackupFilesDir(), "forms.gcm"), "forms-profile-v1");
    }

    Profile load() throws Exception {
        String record = file.read();
        if (record == null) return null;
        JSONObject data = new JSONObject(record);
        String origin = data.getString("origin");
        if (!origin.equals(Rules.origin(origin))) throw new IOException("Malformed saved origin");
        X509Certificate root = null;
        if (data.has("root")) {
            byte[] der = Base64.getDecoder().decode(data.getString("root"));
            root = (X509Certificate) CertificateFactory.getInstance("X.509")
                    .generateCertificate(new ByteArrayInputStream(der));
        }
        String renewal = data.optString("renewal", null);
        String account = data.optString("account", null);
        if ((renewal == null) != (account == null) || (renewal != null && (renewal.isBlank() || account.isBlank()))) {
            throw new IOException("Incomplete saved sign-in");
        }
        return new Profile(origin, data.getBoolean("rememberServer"), root, account, renewal);
    }

    void save(Profile profile) throws Exception {
        JSONObject data = new JSONObject().put("origin", profile.origin())
                .put("rememberServer", profile.rememberServer());
        if (profile.root() != null) {
            data.put("root", Base64.getEncoder().encodeToString(profile.root().getEncoded()));
        }
        if (profile.renewal() != null) {
            data.put("account", profile.account()).put("renewal", profile.renewal());
        }
        file.save(data.toString());
    }
}
