from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0006_ingreso_directo_residentes")]
    operations = [
        migrations.CreateModel(
            name="RecuperacionClave",
            fields=[
                ("usuario", models.OneToOneField(on_delete=models.CASCADE, primary_key=True, serialize=False, to=settings.AUTH_USER_MODEL)),
                ("clave_hash", models.CharField(max_length=128)),
                ("firma_cuenta", models.CharField(max_length=64)),
                ("creada_en", models.DateTimeField()),
                ("expira_en", models.DateTimeField()),
            ],
        )
    ]
