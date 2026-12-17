package lab.pwm.dialog;

import com.google.protobuf.InvalidProtocolBufferException;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

/** Payloads only for the local lesson server with an empty role list. */
public final class LessonMessages {
  private LessonMessages() {}

  /** Require the two fields emitted by the local world, with no extras or duplicate tags. */
  public static void checkWelcome(byte[] payload) {
    if (payload == null) {
      throw new IllegalArgumentException("Missing welcome");
    }
    try {
      var message = LessonWire.GC_10001.parseFrom(payload);
      int nonce = message.getF1();
      int world = message.getF2();
      var expected = LessonWire.GC_10001.newBuilder().setF1(nonce).setF2(world).build();
      if (nonce <= 0 || nonce >= (1 << 30) || world <= 0
          || !Arrays.equals(payload, expected.toByteArray())) {
        throw new IllegalArgumentException("Unexpected welcome");
      }
    } catch (InvalidProtocolBufferException invalid) {
      throw new IllegalArgumentException("Malformed welcome", invalid);
    }
  }

  /** Encode the local ticket as the only populated login field. */
  public static byte[] enter(String ticket) {
    if (ticket == null || ticket.isBlank()
        || !ticket.equals(new String(ticket.getBytes(StandardCharsets.UTF_8), StandardCharsets.UTF_8))) {
      throw new IllegalArgumentException("Invalid lesson ticket");
    }
    return LessonWire.CG_10002.newBuilder().setF6(ticket).build().toByteArray();
  }

  /** Require explicit success and the exact empty-roster projection of this lesson. */
  public static void checkAccepted(byte[] payload) {
    if (payload == null) {
      throw new IllegalArgumentException("Missing login result");
    }
    try {
      var message = LessonWire.GC_10003.parseFrom(payload);
      var expected = LessonWire.GC_10003.newBuilder().setF1(0).setF38(true).build();
      if (!message.equals(expected) || !Arrays.equals(payload, message.toByteArray())) {
        throw new IllegalArgumentException("Unexpected login result");
      }
    } catch (InvalidProtocolBufferException invalid) {
      throw new IllegalArgumentException("Malformed login result", invalid);
    }
  }
}
