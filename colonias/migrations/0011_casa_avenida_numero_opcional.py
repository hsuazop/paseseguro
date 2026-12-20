from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("colonias", "0010_colonia_imagen")]

    operations = [
        migrations.AddField(
            model_name="casa", name="avenida",
            field=models.CharField(max_length=100, blank=True, default="", db_default=""),
        ),
        migrations.AlterField(
            model_name="casa", name="numero", field=models.CharField(max_length=255, blank=True),
        ),
    ]
