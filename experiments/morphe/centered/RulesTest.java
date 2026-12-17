package lab.pwm.dialog;

/** Run the lesson input checks with java -ea. */
public final class RulesTest {
    public static void main(String[] args) {
        for (String blank : new String[]{"", " ", "\t", "\u00a0", "\u2003"}) {
            assert !Rules.present(blank);
            assert !Rules.login(blank, "demo");
        }
        assert Rules.present("127.0.0.1:19545");
        assert !Rules.login("lesson", "");
        assert Rules.login("lesson", " ");
        assert Rules.login("lesson", "demo");
        for (String bad : new String[]{"", "01234", "1234567", "a12345", "12 345", "１２３４５６"}) {
            assert !Rules.code(bad);
        }
        assert Rules.code("000000");
        assert Rules.code("001234");
        assert Rules.code("287082");
    }
}
