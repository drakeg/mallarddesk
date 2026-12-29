from django.db import migrations, models


def rename(old, new):
    def run(apps, schema_editor):
        # Only the untouched default changes; a name someone chose is kept.
        apps.get_model("workspace", "SiteConfiguration").objects.filter(name=old).update(name=new)
    return run


class Migration(migrations.Migration):
    dependencies = [("workspace", "0009_sprint_task_sprint_sprint_sprint_valid_dates")]
    operations = [
        migrations.AlterField("siteconfiguration", "name", models.CharField(default="MallardDesk", max_length=120)),
        migrations.RunPython(rename("Workstead", "MallardDesk"), rename("MallardDesk", "Workstead")),
    ]
