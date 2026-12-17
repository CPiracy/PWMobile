package lab.pwm.wire;

import android.app.Activity;
import android.app.Instrumentation;
import android.os.Bundle;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.DigestOutputStream;
import java.security.MessageDigest;
import java.util.HexFormat;

/** Run the shared Java codec on local synthetic fixtures without network or storage permissions. */
public final class Verify extends Instrumentation {
  @Override
  public void onCreate(Bundle arguments) {
    super.onCreate(arguments);
    start();
  }

  @Override
  public void onStart() {
    var result = new Bundle();
    try {
      result.putString("result", check());
      finish(Activity.RESULT_OK, result);
    } catch (Exception failure) {
      result.putString("error", failure.toString());
      finish(Activity.RESULT_CANCELED, result);
    }
  }

  /** Check the full stream, including row numbers, type names, encoding modes and wire bytes. */
  private String check() throws Exception {
    var assets = getContext().getAssets();
    var digest = MessageDigest.getInstance("SHA-256");
    int count;
    try (var catalog = assets.open("catalog.pb");
        var input = assets.open("input.tsv");
        var replies = new DigestOutputStream(OutputStream.nullOutputStream(), digest)) {
      count = Interop.check(catalog, input, replies);
    }
    String actual = count + " " + HexFormat.of().formatHex(digest.digest());
    try (var expected = assets.open("expected.txt")) {
      String reference = new String(expected.readAllBytes(), StandardCharsets.US_ASCII).trim();
      if (!actual.equals(reference)) {
        throw new IllegalStateException("Output mismatch at end of stream: " + actual);
      }
    }
    return "PASS " + actual;
  }
}
