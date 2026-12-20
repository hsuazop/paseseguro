const fs = require('node:fs');
const path = require('node:path');

module.exports = function patchFcm(project) {
  const file = rel => path.join(project, rel);
  const read = rel => fs.readFileSync(file(rel), 'utf8');
  const write = (rel, data) => fs.writeFileSync(file(rel), data);
  const config = path.resolve(__dirname, '../output/google-services.json');
  const data = JSON.parse(fs.readFileSync(config, 'utf8'));
  const manifest = JSON.parse(read('twa-manifest.json'));
  if (data.project_info?.project_id !== 'residencial-segura' ||
      !data.client?.some(c => c.client_info.android_client_info?.package_name === manifest.packageId)) {
    throw Error('La configuración Android de Firebase no corresponde a Residencial Segura.');
  }
  fs.copyFileSync(config, file('app/google-services.json'));
  if (!read('.gitignore').includes('google-services.json')) fs.appendFileSync(file('.gitignore'), '\ngoogle-services.json\n');
  manifest.enableNotifications = false;
  if (manifest.appVersionCode < 7) {
    manifest.appVersionCode = 7;
    manifest.appVersionName = manifest.appVersion = '1.3.1';
  }
  write('twa-manifest.json', JSON.stringify(manifest, null, 2) + '\n');
  let gradle = read('build.gradle').replaceAll('jcenter()', 'mavenCentral()');
  if (!gradle.includes('com.google.gms:google-services:')) {
    gradle = gradle.replace('dependencies {', "dependencies {\n        classpath 'com.google.gms:google-services:4.6.0'");
  }
  write('build.gradle', gradle);
  let app = read('app/build.gradle').replace(/enableNotifications:\s*true/, 'enableNotifications: false')
    .replace(/versionCode\s+\d+/, 'versionCode ' + manifest.appVersionCode)
    .replace(/versionName\s+["'][^"']+["']/, 'versionName "' + manifest.appVersion + '"');
  if (!app.includes('com.google.gms.google-services')) {
    app = app.replace(/id ['"]com.android.application['"]/, "$&\n    id 'com.google.gms.google-services'");
  }
  if (!app.includes('firebase-messaging')) {
    app += "\ndependencies {\n    implementation platform('com.google.firebase:firebase-bom:35.3.0')\n    implementation 'com.google.firebase:firebase-messaging'\n}\n";
  }
  write('app/build.gradle', app);
  let xml = read('app/src/main/AndroidManifest.xml').replace('android:allowBackup="true"', 'android:allowBackup="false"');
  if (!xml.includes('android.permission.POST_NOTIFICATIONS')) {
    xml = xml.replace('<application', '<uses-permission android:name="android.permission.POST_NOTIFICATIONS"/>\n    <application');
  }
  if (!xml.includes('.AvisosService')) {
    xml = xml.replace('</application>', `
        <meta-data android:name="firebase_messaging_auto_init_enabled" android:value="false"/>
        <meta-data android:name="firebase_analytics_collection_enabled" android:value="false"/>
        <service android:name=".AvisosService" android:exported="false">
            <intent-filter><action android:name="com.google.firebase.MESSAGING_EVENT"/></intent-filter>
        </service>
        <activity android:name=".ActivarAvisos" android:exported="true" android:excludeFromRecents="true"
                  android:theme="@android:style/Theme.Material.Light.Dialog.Alert">
            <intent-filter>
                <action android:name="android.intent.action.VIEW"/>
                <category android:name="android.intent.category.DEFAULT"/>
                <category android:name="android.intent.category.BROWSABLE"/>
                <data android:scheme="residencialsegura" android:host="activar"/>
            </intent-filter>
        </activity>
    </application>`);
  }
  write('app/src/main/AndroidManifest.xml', xml);
  for (const java of ['AvisosService.java', 'ActivarAvisos.java']) {
    fs.copyFileSync(path.join(__dirname, 'android', java), file('app/src/main/java/com/paseseguro/app/' + java));
  }
};
