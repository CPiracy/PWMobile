package lab.pwm.dialog;

import android.content.Context;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.AtomicFile;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** One authenticated, replaceable refresh value for this installation and lab endpoint. */
final class Renewal {
    private static final String ALIAS = "pwm.lesson.renewal";
    private static final int IV_BYTES = 12;
    private static final String TRANSFORM = "AES/GCM/NoPadding";
    private final AtomicFile file;
    private final byte[] binding;

    Renewal(Context context) {
        this(context, new File(context.getNoBackupFilesDir(), "lesson.gcm"));
    }

    Renewal(Context context, File local) {
        this(context, local, LessonApi.ADDRESS);
    }

    Renewal(Context context, File local, String origin) {
        file = new AtomicFile(local);
        binding = (context.getPackageName() + "/" + origin).getBytes(StandardCharsets.UTF_8);
    }

    private SecretKey key(boolean create) throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        SecretKey existing = (SecretKey) store.getKey(ALIAS, null);
        if (existing != null) return existing;
        if (!create) throw new java.security.InvalidKeyException();
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).build());
        return generator.generateKey();
    }

    String read() throws Exception {
        if (!file.getBaseFile().exists()) return null;
        byte[] record = file.readFully();
        if (record.length <= IV_BYTES + 16) throw new IOException("Incomplete renewal");
        Cipher cipher = Cipher.getInstance(TRANSFORM);
        cipher.init(Cipher.DECRYPT_MODE, key(false), new GCMParameterSpec(128, record, 0, IV_BYTES));
        cipher.updateAAD(binding);
        return new String(cipher.doFinal(record, IV_BYTES, record.length - IV_BYTES), StandardCharsets.UTF_8);
    }

    void save(String value) throws Exception {
        Cipher cipher = Cipher.getInstance(TRANSFORM);
        cipher.init(Cipher.ENCRYPT_MODE, key(true));
        cipher.updateAAD(binding);
        byte[] iv = cipher.getIV();
        if (iv.length != IV_BYTES) throw new IOException("Unexpected IV size");
        byte[] ciphertext = cipher.doFinal(value.getBytes(StandardCharsets.UTF_8));
        var stream = file.startWrite();
        try {
            stream.write(iv);
            stream.write(ciphertext);
            file.finishWrite(stream);
        } catch (IOException failure) {
            file.failWrite(stream);
            throw failure;
        }
        if (!value.equals(read())) throw new IOException("Renewal not durable");
    }

    void clear() throws IOException {
        file.delete();
        if (file.getBaseFile().exists()) throw new IOException("Renewal not removed");
    }
}
