from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("colonias", "0009_colonia_google_maps_url")]

    operations = [
        migrations.AddField(
            model_name="colonia",
            name="imagen",
            field=models.ImageField(
                "Imagen de la colonia", upload_to="colonias/imagenes/%Y/%m/", max_length=255,
                blank=True, default="", db_default="",
            ),
        ),
    ]
