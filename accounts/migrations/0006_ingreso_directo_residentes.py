from django.db import migrations


def habilitar_ingreso_directo(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    User.objects.using(schema_editor.connection.alias).filter(
        rol="RESIDENTE",
        is_staff=False,
        is_superuser=False,
        groups__isnull=True,
        user_permissions__isnull=True,
        debe_cambiar_password=True,
    ).update(debe_cambiar_password=False)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0005_agregar_rol_tesorero")]
    operations = [migrations.RunPython(habilitar_ingreso_directo, migrations.RunPython.noop)]
