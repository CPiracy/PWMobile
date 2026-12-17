package lab.pwm.dialog;

/** Shared enablement rules for both Unity lessons. */
final class Rules {
    static boolean present(CharSequence text) {
        return text.codePoints().anyMatch(c -> !Character.isWhitespace(c) && !Character.isSpaceChar(c));
    }

    static boolean login(CharSequence user, CharSequence password) {
        return present(user) && password.length() != 0;
    }

    static boolean code(CharSequence value) {
        return value.length() == 6 && value.chars().allMatch(c -> c >= '0' && c <= '9');
    }
}
