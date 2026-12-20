from django.core.validators import MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accesos", "0004_alter_registrovehicular_personas_and_more")]

    operations = [
        migrations.AddField(
            model_name="vehiculocolonia",
            name="sector",
            field=models.PositiveSmallIntegerField(blank=True, null=True, validators=[MinValueValidator(1)]),
        ),
    ]
