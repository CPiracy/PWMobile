package lab.pwm.dialog;

/** Run the lesson input checks with java -ea. */
public final class RulesTest {
    public static void main(String[] args) {
        for (String blank : new String[]{"", " ", "\t", "\u00a0", "\u2003"}) {
            assert !Rules.present(blank);
            assert !Rules.login(blank, "demo");
        }
        assert "https://local.test:443".equals(Rules.origin(" LOCAL.test "));
        assert "https://127.0.0.1:19545".equals(Rules.origin("https://127.0.0.1:19545/"));
        assert "https://[::1]:443".equals(Rules.origin("[::1]"));
        for (String bad : new String[]{"", "http://host", "a@b", "host:", "host:0", "host:65536",
                "host/other", "host?q", "host#fragment", "bad host", "https://user:pass@host"}) {
            assert Rules.origin(bad) == null : bad;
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
