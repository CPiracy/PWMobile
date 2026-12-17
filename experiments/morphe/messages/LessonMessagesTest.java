import java.util.Base64;
import lab.pwm.dialog.LessonMessages;

/** Run only synthetic payloads produced by the Python catalog. */
public final class LessonMessagesTest {
  private LessonMessagesTest() {}

  /** Stop if a negative example passes the lesson contract. */
  private static void reject(Runnable action) {
    try {
      action.run();
    } catch (IllegalArgumentException expected) {
      return;
    }
    throw new AssertionError("Unexpectedly accepted a negative example");
  }

  /** Verify Python responses and return a synthetic Java request for Python to check. */
  public static void main(String[] args) {
    var decoder = Base64.getDecoder();
    LessonMessages.checkWelcome(decoder.decode(args[0]));
    LessonMessages.checkAccepted(decoder.decode(args[1]));
    for (int i = 2; i < args.length; i++) {
      var payload = decoder.decode(args[i].substring(1));
      switch (args[i].charAt(0)) {
        case 'W' -> reject(() -> LessonMessages.checkWelcome(payload));
        case 'A' -> reject(() -> LessonMessages.checkAccepted(payload));
        default -> throw new AssertionError("Unknown fixture");
      }
    }
    reject(() -> LessonMessages.enter(null));
    reject(() -> LessonMessages.enter(" "));
    reject(() -> LessonMessages.enter("\ud800"));
    System.out.println(Base64.getEncoder().encodeToString(LessonMessages.enter("lesson-example")));
  }
}
