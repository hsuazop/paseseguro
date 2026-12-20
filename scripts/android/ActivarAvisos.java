package com.paseseguro.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.NotificationManager;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.widget.Toast;
import com.google.firebase.messaging.FirebaseMessaging;
import org.json.JSONObject;

public class ActivarAvisos extends Activity {
    private String codigo;
    private static final String PERMISO = "android.permission.POST_NOTIFICATIONS";

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        Uri enlace = getIntent().getData();
        if (enlace == null || !"residencialsegura".equals(enlace.getScheme()) ||
                !"activar".equals(enlace.getHost()) || enlace.getPathSegments().size() != 1) {
            finish();
            return;
        }
        codigo = enlace.getLastPathSegment();
        if (codigo == null || !codigo.matches("[a-zA-Z0-9_-]{43}")) { finish(); return; }
        new AlertDialog.Builder(this).setTitle("Avisos de Residencial Segura")
            .setMessage("Activa avisos solo si lo solicitaste desde tu propia cuenta en esta aplicación.")
            .setPositiveButton("Activar", (d,w) -> {
                AvisosService.canales(this);
                if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(PERMISO) != PackageManager.PERMISSION_GRANTED)
                    requestPermissions(new String[]{PERMISO}, 1);
                else vincular();
            }).setNegativeButton("Cancelar", (d,w) -> finish()).setOnCancelListener(d -> finish()).show();
    }

    @Override public void onRequestPermissionsResult(int id, String[] p, int[] resultado) {
        super.onRequestPermissionsResult(id, p, resultado);
        if (id == 1) vincular();
    }

    private void terminar(String mensaje) {
        runOnUiThread(() -> {
            if (isFinishing() || isDestroyed()) return;
            Toast.makeText(this, mensaje, Toast.LENGTH_LONG).show();
            finish();
        });
    }

    private void vincular() {
        if (!getSystemService(NotificationManager.class).areNotificationsEnabled()) {
            terminar("Permite las notificaciones de Residencial Segura en los ajustes de Android.");
            return;
        }
        FirebaseMessaging.getInstance().getToken().addOnCompleteListener(this, task -> {
            if (!task.isSuccessful()) {
                terminar("Revisa tu conexión y los servicios de Google Play.");
                return;
            }
            new Thread(() -> {
                try {
                    String clave = AvisosService.secreto(this);
                    String token = task.getResult();
                    JSONObject datos = new JSONObject().put("token", token).put("codigo", codigo);
                    JSONObject respuesta = AvisosService.api("vincular/", clave, datos);
                    if (respuesta != null && respuesta.optBoolean("ok")) {
                        AvisosService.prefs(this).edit().putString("instalacion", clave).putString("token", token).apply();
                        FirebaseMessaging.getInstance().setAutoInitEnabled(true);
                        terminar("Avisos de Android activados. Ya puedes probarlos.");
                    } else terminar("El enlace venció. Inicia la activación otra vez desde tu cuenta.");
                } catch (Exception e) {
                    terminar("No se pudo activar. Revisa tu conexión e inténtalo de nuevo.");
                }
            }, "activar-avisos").start();
        });
    }
}
