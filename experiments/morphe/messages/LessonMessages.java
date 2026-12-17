package lab.pwm.dialog;

import com.google.protobuf.InvalidProtocolBufferException;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Arrays;

/** Payloads only for the local lesson server with a display-only role list. */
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

  /** Display-only identity from the two parallel columns of the local reply. */
  public record Role(long id, String name) {}

  /** Accept only an empty or two-character fixture in the server's row-by-row encoding. */
  public static List<Role> checkAccepted(byte[] payload) {
    if (payload == null) {
      throw new IllegalArgumentException("Missing login result");
    }
    try {
      var message = LessonWire.GC_10003.parseFrom(payload);
      int count = message.getF6Count();
      if (count != 0 && count != 2) {
        throw new IllegalArgumentException("Unexpected roster size");
      }
      var roles = new ArrayList<Role>(count);
      var expected = new ByteArrayOutputStream();
      expected.writeBytes(LessonWire.GC_10003.newBuilder().setF1(0).build().toByteArray());
      for (int i = 0; i < count; i++) {
        long id = message.getF6(i);
        String name = message.getF7(i);
        if (id != i + 1 || name.isBlank() || (i > 0 && roles.get(0).name().equals(name))) {
          throw new IllegalArgumentException("Unexpected role identity");
        }
        roles.add(new Role(id, name));
        var row = LessonWire.GC_10003.newBuilder()
            .addF6(id).addF7(name).addF8(message.getF8(i)).addF9(message.getF9(i))
            .addF10(message.getF10(i)).addF11(message.getF11(i)).addF12(message.getF12(i))
            .addF13(message.getF13(i)).addF14(message.getF14(i)).addF15(0)
            .addF21(LessonWire.Aux_400.getDefaultInstance())
            .addF22(LessonWire.Aux_88.getDefaultInstance()).build();
        expected.writeBytes(row.toByteArray());
      }
      expected.writeBytes(LessonWire.GC_10003.newBuilder().setF38(true).build().toByteArray());
      if (!Arrays.equals(payload, expected.toByteArray())) {
        throw new IllegalArgumentException("Unexpected login result");
      }
      return List.copyOf(roles);
    } catch (InvalidProtocolBufferException | IndexOutOfBoundsException invalid) {
      throw new IllegalArgumentException("Malformed login result", invalid);
    }
  }
}
