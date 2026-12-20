import colonias.models
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("colonias", "0008_importacion_residentes"),
    ]

    operations = [
        migrations.AddField(
            model_name="colonia",
            name="google_maps_url",
            field=models.URLField(
                "Referencia de Google Maps", max_length=2048, blank=True, default="", db_default="",
                validators=[colonias.models.validar_google_maps_url],
            ),
        ),
    ]
