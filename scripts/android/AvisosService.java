package com.paseseguro.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;
import android.util.Log;
import com.google.firebase.messaging.FirebaseMessagingService;
import com.google.firebase.messaging.RemoteMessage;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import android.util.Base64;
import org.json.JSONObject;

public class AvisosService extends FirebaseMessagingService {
    static final String BASE = "https://residencialsegura.com";
    static final String SOS = "emergencias", GENERAL = "residencial", VISITAS = "visitas";
    static final long[] VIBRAR = {0, 500, 200, 500, 200, 800};

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences("avisos", MODE_PRIVATE);
    }

    static String secreto(Context c) {
        String actual = prefs(c).getString("instalacion", null);
        if (actual != null) return actual;
        byte[] bytes = new byte[32];
        new SecureRandom().nextBytes(bytes);
        return Base64.encodeToString(bytes, Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP);
    }

    static void canales(Context c) {
        if (Build.VERSION.SDK_INT < 26) return;
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        NotificationChannel sos = new NotificationChannel(SOS, "Emergencias SOS", NotificationManager.IMPORTANCE_HIGH);
        sos.enableVibration(true);
        sos.setVibrationPattern(VIBRAR);
        sos.setLockscreenVisibility(Notification.VISIBILITY_PRIVATE);
        nm.createNotificationChannel(sos);
        NotificationChannel visitas = new NotificationChannel(VISITAS, "Ingreso de visitas", NotificationManager.IMPORTANCE_HIGH);
        visitas.enableVibration(true);
        visitas.setLockscreenVisibility(Notification.VISIBILITY_PRIVATE);
        nm.createNotificationChannel(visitas);
        NotificationChannel general = new NotificationChannel(GENERAL, "Avisos de la residencial", NotificationManager.IMPORTANCE_DEFAULT);
        general.enableVibration(true);
        general.setLockscreenVisibility(Notification.VISIBILITY_PRIVATE);
        nm.createNotificationChannel(general);
    }

    static JSONObject api(String ruta, String credencial, JSONObject datos) throws Exception {
        HttpURLConnection req = (HttpURLConnection)new URL(BASE + "/push/android/" + ruta).openConnection();
        try {
            req.setConnectTimeout(3000);
            req.setReadTimeout(4000);
            req.setUseCaches(false);
            req.setInstanceFollowRedirects(false);
            req.setRequestProperty("Authorization", "Bearer " + credencial);
            if (datos != null) {
                req.setRequestMethod("POST");
                req.setDoOutput(true);
                req.setRequestProperty("Content-Type", "application/json");
                try (OutputStream out = req.getOutputStream()) {
                    out.write(datos.toString().getBytes(StandardCharsets.UTF_8));
                }
            }
            if (req.getResponseCode() != 200) return null;
            try (BufferedReader in = new BufferedReader(new InputStreamReader(req.getInputStream(), StandardCharsets.UTF_8))) {
                return new JSONObject(in.readLine());
            }
        } finally {
            req.disconnect();
        }
    }

    static void renovar(Context c, String token) {
        String clave = prefs(c).getString("instalacion", null);
        if (clave == null || token.equals(prefs(c).getString("token", null))) return;
        try {
            if (api("renovar/", clave, new JSONObject().put("token", token)) != null)
                prefs(c).edit().putString("token", token).apply();
        } catch (Exception e) {
            Log.w("Avisos", "Se reintentará la renovación al abrir la app.");
        }
    }

    @Override public void onNewToken(String token) {
        renovar(this, token);
    }

    @Override public void onMessageReceived(RemoteMessage mensaje) {
        String tipo = mensaje.getData().get("tipo");
        String id = mensaje.getData().get("entrega");
        String clave = prefs(this).getString("instalacion", null);
        if (clave == null || tipo == null || !tipo.matches("sos|ingreso|aviso") ||
            id == null || !id.matches("[1-9][0-9]{0,17}")) return;
        boolean urgente = "sos".equals(tipo);
        boolean ingreso = "ingreso".equals(tipo);
        JSONObject info;
        try {
            info = api("datos/" + tipo + "/" + id + "/", clave, null);
            if (info == null) return; // Sesión cerrada, evento sustituido o ya atendido.
        } catch (Exception e) {
            info = new JSONObject(); // Sin datos privados si no se pudo consultar la sesión.
        }
        canales(this);
        String ruta = info.optString("url", "/");
        if (!ruta.matches("/[a-zA-Z0-9/_#-]*") || ruta.startsWith("//")) ruta = "/";
        Intent abrir = new Intent(this, LauncherActivity.class).setAction(Intent.ACTION_VIEW)
            .setData(Uri.parse(BASE + ruta)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        String identificador = tipo + "-" + id;
        PendingIntent pendiente = PendingIntent.getActivity(this, identificador.hashCode(), abrir,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        boolean alto = urgente || ingreso || info.optBoolean("vibrar", false);
        String canal = ingreso ? VISITAS : (alto ? SOS : GENERAL);
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
            ? new Notification.Builder(this, canal) : new Notification.Builder(this);
        String cuerpo = info.optString("body", urgente ? "Revisa la bandeja SOS."
            : ingreso ? "Consulta el ingreso en tus visitas." : "Consulta tus avisos.");
        builder.setSmallIcon(R.drawable.ic_notification_icon)
            .setContentTitle(info.optString("title", urgente ? "Alerta SOS" : ingreso ? "Ingreso de visita" : "Residencial Segura"))
            .setContentText(cuerpo)
            .setStyle(new Notification.BigTextStyle().bigText(cuerpo))
            .setContentIntent(pendiente).setAutoCancel(true)
            .setVisibility(Notification.VISIBILITY_PRIVATE);
        if (Build.VERSION.SDK_INT < 26) {
            builder.setDefaults(Notification.DEFAULT_SOUND | Notification.DEFAULT_VIBRATE);
            if (alto) builder.setPriority(Notification.PRIORITY_HIGH);
            if (SOS.equals(canal)) builder.setVibrate(VIBRAR);
        }
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm.areNotificationsEnabled()) nm.notify(identificador, 1, builder.build());
    }
}
