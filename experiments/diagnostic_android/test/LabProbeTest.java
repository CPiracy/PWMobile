package org.cpiracy.pwmobile.diagnostics;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;

public final class LabProbeTest {
  public static void main(String[] args) throws IOException {
    HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    server.createContext("/bootstrap", reply -> send(reply, 200, "{\"world\":\"lab\"}"));
    server.createContext("/redirect", reply -> {
      reply.getResponseHeaders().set("Location", "/bootstrap");
      send(reply, 307, "redirect");
    });
    server.createContext("/unavailable", reply -> send(reply, 503, "maintenance"));
    server.createContext("/large", reply -> send(reply, 200, "x".repeat(4097)));
    server.start();
    String endpoint = "http://127.0.0.1:" + server.getAddress().getPort();
    try {
      expect("HTTP 200\n{\"world\":\"lab\"}", LabProbe.check(endpoint + "/bootstrap"));
      expect("HTTP 307\nredirect", LabProbe.check(endpoint + "/redirect"));
      expect("HTTP 503\nmaintenance", LabProbe.check(endpoint + "/unavailable"));
      expect("HTTP 200\n" + "x".repeat(4096) + "\n[Ответ обрезан после 4096 байт]",
          LabProbe.check(endpoint + "/large"));
    } finally {
      server.stop(0);
    }
    System.out.println("4 HTTP probe cases passed");
  }

  private static void send(HttpExchange exchange, int status, String body) throws IOException {
    byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
    try (exchange) {
      exchange.sendResponseHeaders(status, bytes.length);
      exchange.getResponseBody().write(bytes);
    }
  }

  private static void expect(String expected, String actual) {
    if (!expected.equals(actual)) {
      throw new AssertionError("Expected " + expected + ", got " + actual);
    }
  }
}
