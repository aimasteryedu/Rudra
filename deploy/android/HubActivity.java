package ai.rudra.command;

import android.app.Activity;
import android.net.Uri;
import android.os.Bundle;
import android.webkit.*;
import android.widget.*;
import android.view.*;
import android.graphics.Color;
import java.net.URI;

public final class HubActivity extends Activity {
    private WebView browser;
    private String origin;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.rgb(6, 12, 24));
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        setContentView(root);
        LinearLayout bar = new LinearLayout(this);
        root.addView(bar);
        EditText address = new EditText(this);
        address.setHint("https://your-hub.example.com");
        address.setSingleLine(true);
        address.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_URI);
        address.setText(getPreferences(0).getString("hub", ""));
        bar.addView(address, new LinearLayout.LayoutParams(0, -2, 1));
        Button connect = new Button(this);
        connect.setText("Connect");
        bar.addView(connect);
        browser = new WebView(this);
        browser.setBackgroundColor(Color.TRANSPARENT);
        root.addView(browser, new LinearLayout.LayoutParams(-1, 0, 1));
        WebSettings settings = browser.getSettings();
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setDomStorageEnabled(true);
        settings.setJavaScriptEnabled(true);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        browser.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                return request.isForMainFrame() && !origin.equals(uri.getScheme() + "://" + uri.getAuthority());
            }
        });
        connect.setOnClickListener(view -> {
            try {
                URI hub = URI.create(address.getText().toString().trim());
                if (!"https".equals(hub.getScheme()) || hub.getHost() == null || hub.getUserInfo() != null
                    || hub.getQuery() != null || hub.getFragment() != null || !hub.getPath().matches("/?"))
                    throw new IllegalArgumentException();
                origin = "https://" + hub.getAuthority();
                getPreferences(0).edit().putString("hub", origin).apply();
                browser.loadUrl(origin + "/");
                browser.requestFocus();
            } catch (IllegalArgumentException error) {
                address.setError("Enter the HTTPS hub origin only");
            }
        });
        if (address.length() > 0) connect.performClick();
    }
}
