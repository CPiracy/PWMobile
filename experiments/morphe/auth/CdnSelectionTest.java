package lab.pwm.auth;

public final class CdnSelectionTest {
    public static void main(String[] args) {
        String first = "one.test:443";
        String second = "two.test:443";
        String local = "http://127.0.0.1:19544";
        CdnSelection selection = new CdnSelection();
        assert selection.urlFor(first) == null;
        selection.update(first, local);
        assert local.equals(selection.urlFor(first));
        assert selection.urlFor(second) == null;
        assert selection.urlFor(first) == null;
        for (String invalid : new String[]{null, "", " ", "invalid.invalid", "file:///data",
                "https://", "https://user@cdn.test", "http://bad host", "https://cdn.test:70000"}) {
            selection.update(first, local);
            selection.update(first, invalid);
            assert selection.urlFor(first) == null : invalid;
        }
        selection.update(second, "https://cdn.test/assets");
        assert "https://cdn.test/assets".equals(selection.urlFor(second));
        selection.clear();
        assert selection.urlFor(second) == null;
    }
}
