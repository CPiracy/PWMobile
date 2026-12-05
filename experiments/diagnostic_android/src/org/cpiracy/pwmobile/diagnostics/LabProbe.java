package org.cpiracy.pwmobile.diagnostics;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URI;
import java.nio.charset.StandardCharsets;

final class LabProbe {
  static final String ENDPOINT = "http://127.0.0.1:18061/bootstrap";
  private static final int TIMEOUT_MILLIS = 3000;
  private static final int BODY_LIMIT = 4096;

  static String check(String endpoint) {
    HttpURLConnection connection = null;
    String status = "";
    try {
      connection = (HttpURLConnection) URI.create(endpoint).toURL().openConnection(Proxy.NO_PROXY);
      connection.setRequestMethod("GET");
      connection.setInstanceFollowRedirects(false);
      connection.setUseCaches(false);
      connection.setConnectTimeout(TIMEOUT_MILLIS);
      connection.setReadTimeout(TIMEOUT_MILLIS);
      connection.setRequestProperty("Accept", "application/json");
      int code = connection.getResponseCode();
      if (code == -1) {
        return "Некорректный ответ HTTP";
      }
      status = "HTTP " + code;
      InputStream responseStream =
          code >= 400 ? connection.getErrorStream() : connection.getInputStream();
      try (InputStream stream = responseStream) {
        String body = stream == null ? "" : readBody(stream);
        return body.isEmpty() ? status : status + "\n" + body;
      }
    } catch (IOException error) {
      String failure = "Ошибка запроса\n" + error;
      return status.isEmpty() ? failure : status + "\n" + failure;
    } finally {
      if (connection != null) {
        connection.disconnect();
      }
    }
  }

  private static String readBody(InputStream stream) throws IOException {
    byte[] buffer = new byte[BODY_LIMIT + 1];
    int size = 0;
    while (size < buffer.length) {
      int count = stream.read(buffer, size, buffer.length - size);
      if (count < 0) {
        break;
      }
      size += count;
    }
    String text = new String(buffer, 0, Math.min(size, BODY_LIMIT), StandardCharsets.UTF_8);
    return size > BODY_LIMIT ? text + "\n[Ответ обрезан после 4096 байт]" : text;
  }
}
