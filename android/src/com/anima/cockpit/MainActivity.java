package com.anima.cockpit;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.DialogInterface;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.text.InputType;
import android.view.DisplayCutout;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStreamReader;
import java.io.PrintWriter;
import java.io.StringWriter;
import java.nio.charset.StandardCharsets;

public class MainActivity extends Activity {

    private static final String PREFS_NAME = "anima_cockpit_prefs";
    private static final String KEY_SERVER_URL = BuildFlavor.PREF_KEY_SERVER_URL;
    private static final String KEY_HAS_SAVED_BARS = "has_saved_bars";
    private static final String KEY_STATUS_COLOR = "status_bar_color";
    private static final String KEY_DARK_STATUS_ICONS = "dark_status_icons";
    private static final String KEY_NAV_COLOR = "nav_bar_color";
    private static final String KEY_DARK_NAV_ICONS = "dark_nav_icons";

    private static final String DEFAULT_URL = BuildFlavor.DEFAULT_URL;
    private static final int REQ_STORAGE_PERM = 1001;
    private static final long CONNECT_TIMEOUT_MS = 12000L;

    private static final int LIGHT_STATUS_DEFAULT = Color.parseColor("#F5F7FB");
    private static final int LIGHT_NAV_DEFAULT = Color.parseColor("#FFFFFF");
    private static final int DARK_STATUS_DEFAULT = Color.parseColor("#0F1218");
    private static final int DARK_NAV_DEFAULT = Color.parseColor("#171B23");

    private FrameLayout rootContainer;
    private WebView webView;
    private SharedPreferences prefs;
    private long lastBackPressMs = 0L;
    private boolean pageHasError = false;
    private boolean isMainPageLoading = false;
    private int loadGeneration = 0;
    private Runnable connectTimeoutTask = null;
    private String pendingDlUrl = null;
    private String pendingDlName = null;

    private int curStatusColor = LIGHT_STATUS_DEFAULT;
    private boolean curDarkStatusIcons = true;
    private int curNavColor = LIGHT_NAV_DEFAULT;
    private boolean curDarkNavIcons = true;

    private boolean curFullscreen = false;
    private boolean curHideNav = false;
    private int curViewerBgColor = Color.BLACK;
    private boolean curViewerDarkNav = false;

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
        resolveInitialSystemBars();

        rootContainer = new FrameLayout(this);
        rootContainer.setBackgroundColor(curStatusColor);
        rootContainer.setFitsSystemWindows(false);
        rootContainer.setPadding(0, 0, 0, 0);
        setContentView(rootContainer);

        applySystemBars(curStatusColor, curDarkStatusIcons, curNavColor, curDarkNavIcons);

        try {
            checkAndShowLastCrash();
            initWebView();
            loadCurrentServer();
        } catch (Throwable t) {
            showStartupErrorView(t);
        }
    }

    @Override
    protected void onDestroy() {
        cancelConnectTimeout();
        super.onDestroy();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            if (curFullscreen) {
                applyViewerFullscreen(true, curHideNav, curViewerBgColor, curViewerDarkNav);
            } else {
                applySystemBars(curStatusColor, curDarkStatusIcons, curNavColor, curDarkNavIcons);
            }
        }
    }

    private boolean isSystemNightMode() {
        try {
            int mask = getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK;
            return mask == Configuration.UI_MODE_NIGHT_YES;
        } catch (Throwable ignored) {
            return false;
        }
    }

    private void resolveInitialSystemBars() {
        if (prefs != null && prefs.getBoolean(KEY_HAS_SAVED_BARS, false)) {
            curStatusColor = prefs.getInt(KEY_STATUS_COLOR, LIGHT_STATUS_DEFAULT);
            curDarkStatusIcons = prefs.getBoolean(KEY_DARK_STATUS_ICONS, true);
            curNavColor = prefs.getInt(KEY_NAV_COLOR, LIGHT_NAV_DEFAULT);
            curDarkNavIcons = prefs.getBoolean(KEY_DARK_NAV_ICONS, true);
        } else if (isSystemNightMode()) {
            curStatusColor = DARK_STATUS_DEFAULT;
            curDarkStatusIcons = false;
            curNavColor = DARK_NAV_DEFAULT;
            curDarkNavIcons = false;
        } else {
            curStatusColor = LIGHT_STATUS_DEFAULT;
            curDarkStatusIcons = true;
            curNavColor = LIGHT_NAV_DEFAULT;
            curDarkNavIcons = true;
        }
    }

    private void applySystemBars(final int statusColor, final boolean darkStatusIcons,
                                 final int navColor, final boolean darkNavIcons) {
        curStatusColor = statusColor;
        curDarkStatusIcons = darkStatusIcons;
        curNavColor = navColor;
        curDarkNavIcons = darkNavIcons;

        if (curFullscreen) {
            return;
        }

        try {
            if (rootContainer != null) {
                rootContainer.setBackgroundColor(statusColor);
                rootContainer.setFitsSystemWindows(false);
                if (rootContainer.getPaddingTop() != 0 || rootContainer.getPaddingBottom() != 0
                        || rootContainer.getPaddingLeft() != 0 || rootContainer.getPaddingRight() != 0) {
                    rootContainer.setPadding(0, 0, 0, 0);
                }
            }
            final Window window = getWindow();
            if (window == null) return;

            window.clearFlags(WindowManager.LayoutParams.FLAG_TRANSLUCENT_STATUS);
            window.clearFlags(WindowManager.LayoutParams.FLAG_TRANSLUCENT_NAVIGATION);
            window.addFlags(WindowManager.LayoutParams.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS);
            window.setStatusBarColor(statusColor);
            window.setNavigationBarColor(navColor);

            if (Build.VERSION.SDK_INT >= 29) {
                Api29Helper.disableBarContrast(window);
            }

            applyBarIcons(window, darkStatusIcons, darkNavIcons);

            if (rootContainer != null) {
                rootContainer.post(new Runnable() {
                    @Override
                    public void run() {
                        try {
                            if (!curFullscreen) {
                                applyBarIcons(getWindow(), curDarkStatusIcons, curDarkNavIcons);
                            }
                        } catch (Throwable ignored) {
                        }
                    }
                });
            }
        } catch (Throwable ignored) {
        }
    }

    private void applyViewerFullscreen(final boolean fullscreen, final boolean hideNav,
                                       final int bgColor, final boolean darkNavIcons) {
        curFullscreen = fullscreen;
        curHideNav = hideNav;
        curViewerBgColor = bgColor;
        curViewerDarkNav = darkNavIcons;

        try {
            final Window window = getWindow();
            if (window == null) return;

            if (fullscreen) {
                if (Build.VERSION.SDK_INT >= 28) {
                    Api28Helper.setCutoutShortEdges(window, true);
                }
                if (rootContainer != null) {
                    rootContainer.setBackgroundColor(bgColor);
                    rootContainer.setFitsSystemWindows(false);
                    rootContainer.setPadding(0, 0, 0, 0);
                }
                window.clearFlags(WindowManager.LayoutParams.FLAG_TRANSLUCENT_STATUS);
                window.clearFlags(WindowManager.LayoutParams.FLAG_TRANSLUCENT_NAVIGATION);
                window.addFlags(WindowManager.LayoutParams.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS);
                window.setStatusBarColor(Color.TRANSPARENT);
                window.setNavigationBarColor(Color.TRANSPARENT);

                if (Build.VERSION.SDK_INT >= 29) {
                    Api29Helper.disableBarContrast(window);
                }

                if (Build.VERSION.SDK_INT >= 30) {
                    Api30Helper.setFullscreen(window, true, hideNav, darkNavIcons);
                } else {
                    View decor = window.getDecorView();
                    if (decor != null) {
                        int flags = View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                                | View.SYSTEM_UI_FLAG_FULLSCREEN
                                | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY;
                        if (hideNav) {
                            flags |= View.SYSTEM_UI_FLAG_HIDE_NAVIGATION;
                        } else if (Build.VERSION.SDK_INT >= 26 && darkNavIcons) {
                            flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                        }
                        decor.setSystemUiVisibility(flags);
                    }
                }
                if (rootContainer != null) {
                    rootContainer.requestApplyInsets();
                }
            } else {
                if (Build.VERSION.SDK_INT >= 28) {
                    Api28Helper.setCutoutShortEdges(window, false);
                }
                if (Build.VERSION.SDK_INT >= 30) {
                    Api30Helper.setFullscreen(window, false, false, curDarkNavIcons);
                } else {
                    View decor = window.getDecorView();
                    if (decor != null) {
                        decor.setSystemUiVisibility(View.SYSTEM_UI_FLAG_VISIBLE);
                    }
                }
                if (rootContainer != null) {
                    rootContainer.setFitsSystemWindows(false);
                    rootContainer.setPadding(0, 0, 0, 0);
                }
                View decor = window.getDecorView();
                if (decor != null) {
                    decor.requestApplyInsets();
                }
                applySystemBars(curStatusColor, curDarkStatusIcons, curNavColor, curDarkNavIcons);
                if (rootContainer != null) {
                    rootContainer.post(new Runnable() {
                        @Override
                        public void run() {
                            try {
                                if (!curFullscreen) {
                                    rootContainer.setFitsSystemWindows(false);
                                    rootContainer.setPadding(0, 0, 0, 0);
                                    View d = getWindow() != null ? getWindow().getDecorView() : null;
                                    if (d != null) d.requestApplyInsets();
                                }
                            } catch (Throwable ignored) {
                            }
                        }
                    });
                }
            }
        } catch (Throwable ignored) {
        }
    }

    private String buildSafeInsetsJson() {
        float density = getResources().getDisplayMetrics().density;
        if (density <= 0f) density = 1f;
        int cutoutTopPx = 0;
        int statusTopPx = 0;
        int navBottomPx = 0;

        try {
            if (Build.VERSION.SDK_INT >= 28 && rootContainer != null) {
                cutoutTopPx = Api28Helper.getCutoutTopPx(rootContainer);
            }
            if (Build.VERSION.SDK_INT >= 30 && rootContainer != null) {
                statusTopPx = Api30Helper.getStatusTopPx(rootContainer);
                navBottomPx = Api30Helper.getNavBottomPx(rootContainer);
            } else if (rootContainer != null) {
                WindowInsets insets = rootContainer.getRootWindowInsets();
                if (insets != null) {
                    statusTopPx = insets.getStableInsetTop();
                    navBottomPx = insets.getStableInsetBottom();
                }
            }
            if (statusTopPx <= 0) {
                int resId = getResources().getIdentifier("status_bar_height", "dimen", "android");
                if (resId > 0) statusTopPx = getResources().getDimensionPixelSize(resId);
            }
        } catch (Throwable ignored) {
        }

        int cutoutTopDp = Math.round(cutoutTopPx / density);
        int statusTopDp = Math.round(statusTopPx / density);
        int navBottomDp = Math.round(navBottomPx / density);
        return "{\"cutoutTop\":" + cutoutTopDp + ",\"statusTop\":" + statusTopDp + ",\"navBottom\":" + navBottomDp + "}";
    }

    private void applyBarIcons(Window window, boolean darkStatusIcons, boolean darkNavIcons) {
        if (window == null) return;
        if (Build.VERSION.SDK_INT >= 30) {
            Api30Helper.setBarAppearance(window, darkStatusIcons, darkNavIcons);
        } else {
            View decor = window.getDecorView();
            if (decor != null) {
                int flags = decor.getSystemUiVisibility();
                if (darkStatusIcons) {
                    flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                } else {
                    flags &= ~View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                }
                if (Build.VERSION.SDK_INT >= 26) {
                    if (darkNavIcons) {
                        flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                    } else {
                        flags &= ~View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                    }
                }
                decor.setSystemUiVisibility(flags);
            }
        }
    }

    private int parseColorOrFallback(String hex, int fallback) {
        if (hex == null) return fallback;
        String s = hex.trim();
        if (s.isEmpty()) return fallback;
        if (!s.startsWith("#")) s = "#" + s;
        try {
            return Color.parseColor(s);
        } catch (Throwable ignored) {
            return fallback;
        }
    }

    private static final class Api28Helper {
        static void setCutoutShortEdges(Window window, boolean enabled) {
            if (window == null || Build.VERSION.SDK_INT < 28) return;
            try {
                WindowManager.LayoutParams lp = window.getAttributes();
                lp.layoutInDisplayCutoutMode = enabled
                        ? WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
                        : WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_DEFAULT;
                window.setAttributes(lp);
            } catch (Throwable ignored) {
            }
        }

        static int getCutoutTopPx(View view) {
            if (view == null || Build.VERSION.SDK_INT < 28) return 0;
            try {
                WindowInsets insets = view.getRootWindowInsets();
                if (insets != null) {
                    DisplayCutout cutout = insets.getDisplayCutout();
                    if (cutout != null) {
                        return cutout.getSafeInsetTop();
                    }
                }
            } catch (Throwable ignored) {
            }
            return 0;
        }
    }

    private static final class Api29Helper {
        static void disableBarContrast(Window window) {
            if (window == null || Build.VERSION.SDK_INT < 29) return;
            try {
                window.setStatusBarContrastEnforced(false);
                window.setNavigationBarContrastEnforced(false);
            } catch (Throwable ignored) {
            }
        }
    }

    private static final class Api30Helper {
        static void setBarAppearance(Window window, boolean darkStatusIcons, boolean darkNavIcons) {
            if (window == null || Build.VERSION.SDK_INT < 30) return;
            WindowInsetsController controller = window.getInsetsController();
            if (controller != null) {
                controller.setSystemBarsAppearance(
                        darkStatusIcons ? WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS : 0,
                        WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                );
                controller.setSystemBarsAppearance(
                        darkNavIcons ? WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS : 0,
                        WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
                );
            }
        }

        static void setFullscreen(Window window, boolean fullscreen, boolean hideNav, boolean darkNavIcons) {
            if (window == null || Build.VERSION.SDK_INT < 30) return;
            try {
                window.setDecorFitsSystemWindows(!fullscreen);
                WindowInsetsController controller = window.getInsetsController();
                if (controller != null) {
                    if (fullscreen) {
                        controller.setSystemBarsBehavior(
                                WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                        );
                        if (hideNav) {
                            controller.hide(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
                        } else {
                            controller.hide(WindowInsets.Type.statusBars());
                            controller.show(WindowInsets.Type.navigationBars());
                        }
                        controller.setSystemBarsAppearance(
                                darkNavIcons ? WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS : 0,
                                WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
                        );
                    } else {
                        controller.show(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
                    }
                }
            } catch (Throwable ignored) {
            }
        }

        static int getStatusTopPx(View view) {
            if (view == null || Build.VERSION.SDK_INT < 30) return 0;
            try {
                WindowInsets insets = view.getRootWindowInsets();
                if (insets != null) {
                    return insets.getInsetsIgnoringVisibility(WindowInsets.Type.statusBars()).top;
                }
            } catch (Throwable ignored) {
            }
            return 0;
        }

        static int getNavBottomPx(View view) {
            if (view == null || Build.VERSION.SDK_INT < 30) return 0;
            try {
                WindowInsets insets = view.getRootWindowInsets();
                if (insets != null) {
                    return insets.getInsetsIgnoringVisibility(WindowInsets.Type.navigationBars()).bottom;
                }
            } catch (Throwable ignored) {
            }
            return 0;
        }
    }

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    private void initWebView() {
        webView = new WebView(this);
        webView.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
        ));
        webView.setBackgroundColor(curStatusColor);
        webView.setOverScrollMode(View.OVER_SCROLL_NEVER);
        rootContainer.removeAllViews();
        rootContainer.addView(webView);

        WebSettings ws = webView.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        try { ws.setDatabaseEnabled(true); } catch (Throwable ignored) {}
        try { ws.setUseWideViewPort(true); } catch (Throwable ignored) {}
        try { ws.setLoadWithOverviewMode(true); } catch (Throwable ignored) {}
        try { ws.setBuiltInZoomControls(false); } catch (Throwable ignored) {}
        try { ws.setDisplayZoomControls(false); } catch (Throwable ignored) {}
        try { ws.setSupportZoom(false); } catch (Throwable ignored) {}
        try { ws.setMediaPlaybackRequiresUserGesture(false); } catch (Throwable ignored) {}
        try { ws.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW); } catch (Throwable ignored) {}
        try { ws.setCacheMode(WebSettings.LOAD_DEFAULT); } catch (Throwable ignored) {}
        try {
            String ua = ws.getUserAgentString();
            if (ua != null) {
                ws.setUserAgentString(ua + " AnimaCockpitAndroid/" + BuildFlavor.VERSION_NAME);
            }
        } catch (Throwable ignored) {}

        try {
            CookieManager cm = CookieManager.getInstance();
            cm.setAcceptCookie(true);
            cm.setAcceptThirdPartyCookies(webView, true);
        } catch (Throwable ignored) {}

        webView.addJavascriptInterface(new AnimaJsBridge(), "AnimaAndroid");
        webView.setWebChromeClient(new WebChromeClient());
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                if (url != null && !url.startsWith("data:")) {
                    pageHasError = false;
                    isMainPageLoading = true;
                }
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (url != null && !url.startsWith("data:")) {
                    isMainPageLoading = false;
                    cancelConnectTimeout();
                }
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request != null && request.isForMainFrame()) {
                    isMainPageLoading = false;
                    cancelConnectTimeout();
                    pageHasError = true;
                    String desc = (error != null && error.getDescription() != null)
                            ? error.getDescription().toString()
                            : "无法连接到服务";
                    showOfflinePage(getServerUrl(), desc);
                }
            }
        });

        webView.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent, String contentDisposition, String mimetype, long contentLength) {
                String filename = URLUtil.guessFileName(url, contentDisposition, mimetype);
                enqueueSystemDownload(url, filename);
            }
        });
    }

    private int getDialogTheme() {
        return curDarkStatusIcons
                ? android.R.style.Theme_DeviceDefault_Light_Dialog_Alert
                : android.R.style.Theme_DeviceDefault_Dialog_Alert;
    }

    private void checkAndShowLastCrash() {
        try {
            File f = new File(getFilesDir(), AnimaApp.CRASH_FILE);
            if (!f.exists() || f.length() <= 0) return;
            StringBuilder sb = new StringBuilder();
            BufferedReader br = new BufferedReader(new InputStreamReader(new FileInputStream(f), StandardCharsets.UTF_8));
            String line;
            while ((line = br.readLine()) != null) {
                sb.append(line).append('\n');
                if (sb.length() > 4000) break;
            }
            br.close();
            f.delete();
            final String trace = sb.toString();
            new AlertDialog.Builder(this, getDialogTheme())
                    .setTitle("检测到上次异常退出日志")
                    .setMessage(trace)
                    .setPositiveButton("复制日志", new DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(DialogInterface dialog, int which) {
                            copyText(trace);
                        }
                    })
                    .setNegativeButton("关闭", null)
                    .show();
        } catch (Throwable ignored) {
        }
    }

    private void showStartupErrorView(Throwable t) {
        applySystemBars(DARK_STATUS_DEFAULT, false, DARK_STATUS_DEFAULT, false);
        StringWriter sw = new StringWriter();
        if (t != null) {
            t.printStackTrace(new PrintWriter(sw));
        }
        final String trace = "SDK=" + Build.VERSION.SDK_INT + " (" + Build.MODEL + ")\n\n" + sw.toString();

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(DARK_STATUS_DEFAULT);

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (18 * getResources().getDisplayMetrics().density);
        box.setPadding(pad, pad, pad, pad);

        TextView title = new TextView(this);
        title.setText("Anima 驾驶舱启动异常");
        title.setTextColor(Color.parseColor("#F87171"));
        title.setTextSize(18f);
        box.addView(title);

        TextView body = new TextView(this);
        body.setText(trace);
        body.setTextColor(Color.parseColor("#E6EDF7"));
        body.setTextSize(12f);
        body.setTextIsSelectable(true);
        body.setPadding(0, pad / 2, 0, pad);
        box.addView(body);

        Button copyBtn = new Button(this);
        copyBtn.setText("复制错误信息");
        copyBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                copyText(trace);
            }
        });
        box.addView(copyBtn);

        scroll.addView(box);
        rootContainer.removeAllViews();
        rootContainer.addView(scroll);
    }

    private void copyText(String text) {
        try {
            ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            if (cm != null) {
                cm.setPrimaryClip(ClipData.newPlainText("AnimaLog", text));
                Toast.makeText(this, "已复制到剪贴板", Toast.LENGTH_SHORT).show();
            }
        } catch (Throwable ignored) {
        }
    }

    private String getServerUrl() {
        String raw = prefs.getString(KEY_SERVER_URL, DEFAULT_URL);
        return normalizeServerUrl(raw);
    }

    private String normalizeServerUrl(String raw) {
        String s = raw == null ? "" : raw.trim();
        if (s.isEmpty()) {
            return DEFAULT_URL;
        }
        if (!s.startsWith("http://") && !s.startsWith("https://")) {
            s = "http://" + s;
        }
        while (s.endsWith("/")) {
            s = s.substring(0, s.length() - 1);
        }
        Uri uri = Uri.parse(s);
        String path = uri.getPath();
        if (!s.startsWith("https://") && uri.getPort() == -1 && (path == null || path.isEmpty())) {
            s = s + ":" + BuildFlavor.DEFAULT_PORT;
        }
        uri = Uri.parse(s);
        path = uri.getPath();
        if (path == null || path.isEmpty() || "/".equals(path)) {
            s = s + "/anima-mobile";
        }
        return s;
    }

    private void cancelConnectTimeout() {
        if (rootContainer != null && connectTimeoutTask != null) {
            rootContainer.removeCallbacks(connectTimeoutTask);
        }
        connectTimeoutTask = null;
    }

    private void loadCurrentServer() {
        if (webView == null) return;
        cancelConnectTimeout();
        pageHasError = false;
        isMainPageLoading = true;
        final int gen = ++loadGeneration;
        final String targetUrl = getServerUrl();
        webView.loadUrl(targetUrl);
        if (rootContainer != null) {
            connectTimeoutTask = new Runnable() {
                @Override
                public void run() {
                    if (gen == loadGeneration && isMainPageLoading && !pageHasError) {
                        isMainPageLoading = false;
                        pageHasError = true;
                        try {
                            if (webView != null) {
                                webView.stopLoading();
                            }
                        } catch (Throwable ignored) {
                        }
                        showOfflinePage(targetUrl, "连接超时（12 秒无响应）");
                    }
                }
            };
            rootContainer.postDelayed(connectTimeoutTask, CONNECT_TIMEOUT_MS);
        }
    }

    private void showOfflinePage(String url, String reason) {
        if (webView == null) return;
        boolean light = curDarkStatusIcons;
        String bg = light ? "#f5f7fb" : "#0f1218";
        String card = light ? "#ffffff" : "#171b23";
        String border = light ? "rgba(15,23,42,0.10)" : "rgba(255,255,255,0.10)";
        String text = light ? "#161b24" : "#e6eaf2";
        String sub = light ? "#5b6475" : "#9aa4b5";
        String btnBg = light ? "#eaeff7" : "#212733";
        String priBg = light ? "#2b59c3" : "#8ab4f8";
        String priText = light ? "#ffffff" : "#0a1e42";

        String safeUrl = escapeHtml(url);
        String safeReason = escapeHtml(reason);
        String html = "<!doctype html><html><head><meta charset='utf-8'/>"
                + "<meta name='viewport' content='width=device-width,initial-scale=1,user-scalable=no'/>"
                + "<style>"
                + "body{margin:0;background:" + bg + ";color:" + text + ";font-family:sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;padding:24px;box-sizing:border-box;}"
                + ".box{width:100%;max-width:420px;background:" + card + ";border:1px solid " + border + ";border-radius:18px;padding:22px;text-align:center;}"
                + "h2{margin:0 0 10px;font-size:18px;}"
                + "p{margin:6px 0;font-size:13px;color:" + sub + ";line-height:1.5;word-break:break-all;}"
                + ".btns{display:flex;gap:10px;margin-top:18px;}"
                + "button{flex:1;height:42px;border-radius:12px;border:none;background:" + btnBg + ";color:" + text + ";font-size:14px;font-weight:600;}"
                + "button.pri{background:" + priBg + ";color:" + priText + ";}"
                + "</style></head><body><div class='box'>"
                + "<h2>" + escapeHtml(BuildFlavor.OFFLINE_TITLE) + "</h2>"
                + "<p>目标地址：" + safeUrl + "</p>"
                + "<p>原因：" + safeReason + "</p>"
                + "<p>" + escapeHtml(BuildFlavor.OFFLINE_HINT) + "</p>"
                + "<div class='btns'>"
                + "<button onclick='AnimaAndroid.openSettings()'>修改地址</button>"
                + "<button class='pri' onclick='AnimaAndroid.reload()'>重试连接</button>"
                + "</div></div></body></html>";
        webView.loadDataWithBaseURL(null, html, "text/html", "utf-8", null);
    }

    private String escapeHtml(String s) {
        if (s == null) return "";
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    }

    private void showServerSettingsDialog() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (18 * getResources().getDisplayMetrics().density);
        box.setPadding(pad, pad / 2, pad, 0);

        TextView hint = new TextView(this);
        hint.setText(BuildFlavor.SETTINGS_HINT);
        hint.setTextSize(13f);
        hint.setPadding(0, 0, 0, pad / 2);

        final EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setSingleLine(true);
        input.setText(getServerUrl());
        input.setSelection(input.getText().length());

        box.addView(hint);
        box.addView(input);

        new AlertDialog.Builder(this, getDialogTheme())
                .setTitle(BuildFlavor.SETTINGS_TITLE)
                .setView(box)
                .setPositiveButton("保存并连接", new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface dialog, int which) {
                        String nextUrl = normalizeServerUrl(input.getText().toString());
                        prefs.edit().putString(KEY_SERVER_URL, nextUrl).apply();
                        loadCurrentServer();
                        Toast.makeText(MainActivity.this, "正在连接 " + nextUrl, Toast.LENGTH_SHORT).show();
                    }
                })
                .setNeutralButton("刷新当前页", new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface dialog, int which) {
                        loadCurrentServer();
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private String sanitizeFilename(String raw) {
        String name = raw == null ? "" : raw.trim();
        int slash = Math.max(name.lastIndexOf('/'), name.lastIndexOf('\\'));
        if (slash >= 0 && slash < name.length() - 1) {
            name = name.substring(slash + 1);
        }
        String stem = name;
        String ext = "png";
        int dot = name.lastIndexOf('.');
        if (dot > 0 && dot < name.length() - 1) {
            stem = name.substring(0, dot);
            ext = name.substring(dot + 1).replaceAll("[^a-zA-Z0-9]", "");
            if (ext.isEmpty()) ext = "png";
        }
        stem = stem.replaceAll("[\\\\/:*?\"<>|%#?&;\\x00-\\x1F\\s]+", "_")
                .replaceAll("_+", "_")
                .replaceAll("^_+|_+$", "");
        if (stem.isEmpty()) {
            stem = "Anima_" + System.currentTimeMillis();
        }
        return stem + "." + ext;
    }

    private void enqueueSystemDownload(String url, String filename) {
        if (url == null || url.isEmpty()) return;
        String safeName = sanitizeFilename(filename);

        if (Build.VERSION.SDK_INT < 29) {
            if (checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
                pendingDlUrl = url;
                pendingDlName = safeName;
                requestPermissions(new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE}, REQ_STORAGE_PERM);
                return;
            }
        }

        try {
            DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
            if (dm == null) {
                Toast.makeText(this, "系统下载服务不可用", Toast.LENGTH_SHORT).show();
                return;
            }
            String savedRel = "Anima/" + safeName;
            try {
                DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
                req.setTitle(safeName);
                req.setDescription("Anima 驾驶舱图片下载");
                req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, savedRel);
                req.allowScanningByMediaScanner();
                dm.enqueue(req);
            } catch (Exception subErr) {
                // 部分 ROM/Android 版本对子目录路径限制较严，自动回退至 Download 根目录
                savedRel = safeName;
                DownloadManager.Request reqFallback = new DownloadManager.Request(Uri.parse(url));
                reqFallback.setTitle(safeName);
                reqFallback.setDescription("Anima 驾驶舱图片下载");
                reqFallback.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                reqFallback.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, savedRel);
                reqFallback.allowScanningByMediaScanner();
                dm.enqueue(reqFallback);
            }
            Toast.makeText(this, "已保存到 Download/" + savedRel, Toast.LENGTH_SHORT).show();
        } catch (Exception e) {
            Toast.makeText(this, "下载失败: " + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_STORAGE_PERM && pendingDlUrl != null) {
            String u = pendingDlUrl;
            String n = pendingDlName;
            pendingDlUrl = null;
            pendingDlName = null;
            if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                enqueueSystemDownload(u, n);
            } else {
                Toast.makeText(this, "未授予存储权限，无法保存文件", Toast.LENGTH_SHORT).show();
            }
        }
    }

    @Override
    public void onBackPressed() {
        if (pageHasError || webView == null) {
            handleDoubleBackExit();
            return;
        }
        try {
            webView.evaluateJavascript(
                    "(function(){ return window.__animaHandleBack ? window.__animaHandleBack() : 'none'; })()",
                    new ValueCallback<String>() {
                        @Override
                        public void onReceiveValue(String value) {
                            if (value != null) {
                                String cleaned = value.replace("\"", "").trim();
                                if (!cleaned.isEmpty() && !"none".equals(cleaned) && !"null".equals(cleaned)) {
                                    return;
                                }
                            }
                            if (webView.canGoBack()) {
                                String cur = webView.getUrl();
                                if (cur != null && !cur.startsWith("data:") && !cur.equals(getServerUrl())) {
                                    webView.goBack();
                                    return;
                                }
                            }
                            handleDoubleBackExit();
                        }
                    }
            );
        } catch (Throwable ignored) {
            handleDoubleBackExit();
        }
    }

    private void handleDoubleBackExit() {
        long now = System.currentTimeMillis();
        if (now - lastBackPressMs < 2000L) {
            finish();
        } else {
            lastBackPressMs = now;
            Toast.makeText(this, "再滑一次退出 Anima 驾驶舱", Toast.LENGTH_SHORT).show();
        }
    }

    public final class AnimaJsBridge {
        @JavascriptInterface
        public void openSettings() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    showServerSettingsDialog();
                }
            });
        }

        @JavascriptInterface
        public void reload() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    loadCurrentServer();
                }
            });
        }

        @JavascriptInterface
        public void downloadFile(final String url, final String filename) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    enqueueSystemDownload(url, filename);
                }
            });
        }

        @JavascriptInterface
        public void setSystemBars(final String statusColorHex, final boolean darkStatusIcons,
                                  final String navColorHex, final boolean darkNavIcons,
                                  final boolean persist) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    int sColor = parseColorOrFallback(statusColorHex, curStatusColor);
                    int nColor = parseColorOrFallback(navColorHex, curNavColor);
                    applySystemBars(sColor, darkStatusIcons, nColor, darkNavIcons);
                    if (webView != null && persist) {
                        webView.setBackgroundColor(sColor);
                    }
                    if (persist && prefs != null) {
                        prefs.edit()
                                .putBoolean(KEY_HAS_SAVED_BARS, true)
                                .putInt(KEY_STATUS_COLOR, sColor)
                                .putBoolean(KEY_DARK_STATUS_ICONS, darkStatusIcons)
                                .putInt(KEY_NAV_COLOR, nColor)
                                .putBoolean(KEY_DARK_NAV_ICONS, darkNavIcons)
                                .apply();
                    }
                }
            });
        }

        @JavascriptInterface
        public void setViewerFullscreen(final boolean fullscreen, final boolean hideNav,
                                        final String bgColorHex, final boolean darkNavIcons) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    int bg = parseColorOrFallback(bgColorHex, Color.BLACK);
                    applyViewerFullscreen(fullscreen, hideNav, bg, darkNavIcons);
                }
            });
        }

        @JavascriptInterface
        public String getSafeInsetsJson() {
            return buildSafeInsetsJson();
        }
    }
}
