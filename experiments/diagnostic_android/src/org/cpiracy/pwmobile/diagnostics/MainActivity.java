package org.cpiracy.pwmobile.diagnostics;

import android.app.Activity;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

public final class MainActivity extends Activity {
  @Override
  protected void onCreate(Bundle savedInstanceState) {
    super.onCreate(savedInstanceState);

    LinearLayout content = new LinearLayout(this);
    content.setOrientation(LinearLayout.VERTICAL);
    int margin = Math.round(24 * getResources().getDisplayMetrics().density);
    content.setPadding(margin, margin, margin, margin);

    TextView title = new TextView(this);
    title.setText("Состояние стенда");
    title.setTextSize(26);
    content.addView(title);

    TextView version = new TextView(this);
    version.setText("Android " + Build.VERSION.RELEASE + " (API " + Build.VERSION.SDK_INT + ")");
    content.addView(version);

    TextView endpoint = new TextView(this);
    endpoint.setText("GET " + LabProbe.ENDPOINT);
    endpoint.setTypeface(Typeface.MONOSPACE);
    endpoint.setPadding(0, margin, 0, 0);
    content.addView(endpoint);

    Button check = new Button(this);
    check.setText("Проверить API");
    content.addView(check);

    TextView result = new TextView(this);
    result.setTypeface(Typeface.MONOSPACE);
    result.setPadding(0, margin, 0, 0);
    result.setTextIsSelectable(true);
    result.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
    content.addView(result);
    check.setOnClickListener(view -> checkApi(check, result));

    ScrollView scroll = new ScrollView(this);
    scroll.addView(content);
    setContentView(scroll);
  }

  private void checkApi(Button button, TextView result) {
    button.setEnabled(false);
    result.setText("Запрос выполняется…");
    new Thread(() -> {
      long start = SystemClock.elapsedRealtime();
      String response = LabProbe.check(LabProbe.ENDPOINT);
      long elapsed = SystemClock.elapsedRealtime() - start;
      runOnUiThread(() -> {
        if (!isDestroyed()) {
          result.setText(elapsed + " мс\n" + response);
          button.setEnabled(true);
        }
      });
    }, "pwm-lab-probe").start();
  }
}
