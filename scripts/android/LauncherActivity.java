package com.paseseguro.app;

import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URL;

public class LauncherActivity extends com.google.androidbrowserhelper.trusted.LauncherActivity {
    private static final String RECUPERACION = "https://residencialsegura.com/recuperar/";
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable reintentar = this::comprobar;
    private boolean visible, consultando, abierta, recuperar;
    private TextView estado;
    private Button boton;

    @Override protected boolean shouldLaunchImmediately() { return false; }

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (isFinishing()) return;
        if (AvisosService.prefs(this).contains("instalacion")) {
            com.google.firebase.messaging.FirebaseMessaging.getInstance().getToken()
                .addOnSuccessListener(token -> new Thread(() -> AvisosService.renovar(getApplicationContext(), token),
                                                          "renovar-avisos").start());
        }
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setGravity(Gravity.CENTER);
        int margen = (int)(24 * getResources().getDisplayMetrics().density);
        panel.setPadding(margen, margen, margen, margen);
        panel.setBackgroundColor(Color.rgb(244, 247, 251));
        TextView titulo = new TextView(this);
        titulo.setText("Residencial Segura");
        titulo.setTextSize(24);
        titulo.setTextColor(Color.rgb(21, 59, 99));
        panel.addView(titulo);
        estado = new TextView(this);
        estado.setGravity(Gravity.CENTER);
        estado.setPadding(0, margen, 0, margen);
        estado.setTextColor(Color.rgb(43, 65, 83));
        estado.setAccessibilityLiveRegion(android.view.View.ACCESSIBILITY_LIVE_REGION_POLITE);
        panel.addView(estado);
        boton = new Button(this);
        boton.setText("Reintentar ahora");
        boton.setOnClickListener(v -> comprobar());
        panel.addView(boton);
        setContentView(panel);
    }

    @Override protected void onStart() {
        super.onStart();
        visible = true;
        if (!isFinishing() && estado != null) comprobar();
    }

    @Override protected void onStop() {
        visible = false;
        handler.removeCallbacks(reintentar);
        super.onStop();
    }

    private void comprobar() {
        if (!visible || consultando || abierta) return;
        handler.removeCallbacks(reintentar);
        consultando = true;
        boton.setEnabled(false);
        estado.setText("Conectando con tu residencial…");
        new Thread(() -> {
            boolean disponible = disponible();
            handler.post(() -> {
                consultando = false;
                if (!visible || isDestroyed() || isFinishing()) return;
                if (disponible) {
                    recuperar = getPreferences(MODE_PRIVATE).getBoolean("recuperar", false);
                    abierta = true;
                    launchTwa();
                    getPreferences(MODE_PRIVATE).edit().remove("recuperar").apply();
                } else {
                    getPreferences(MODE_PRIVATE).edit().putBoolean("recuperar", true).apply();
                    estado.setText("El servicio todavía no responde. Al volver la conexión podrás iniciar sesión de nuevo.");
                    boton.setEnabled(true);
                    handler.postDelayed(reintentar, 10000);
                }
            });
        }, "disponibilidad-residencial").start();
    }

    private boolean disponible() {
        HttpURLConnection conexion = null;
        try {
            conexion = (HttpURLConnection)new URL(RECUPERACION).openConnection();
            conexion.setConnectTimeout(5000);
            conexion.setReadTimeout(5000);
            conexion.setUseCaches(false);
            conexion.setInstanceFollowRedirects(false);
            conexion.setRequestMethod("HEAD");
            return conexion.getResponseCode() == 204 && "1".equals(conexion.getHeaderField("X-Residencial-Disponible"));
        } catch (IOException error) {
            return false;
        } finally {
            if (conexion != null) conexion.disconnect();
        }
    }

    @Override protected Uri getLaunchingUrl() {
        return recuperar ? Uri.parse(RECUPERACION) : super.getLaunchingUrl();
    }
}
