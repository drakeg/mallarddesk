import re
from django.db import migrations, models
from django.db.models import functions


# PostgreSQL can't change a table and its rows in the same transaction, so this stands apart from 0014.
def number(apps,schema_editor):
    """Give existing projects a key, and existing tasks the number people already know: their ID."""
    Project,Task=apps.get_model("workspace","Project"),apps.get_model("workspace","Task")
    for project in Project.objects.order_by("pk"):
        words=re.findall(r"[A-Z0-9]+",project.name.upper())
        base=("".join(w[0] for w in words)[:4] if len(words)>1 else "".join(words)[:4]).lstrip("0123456789")
        if len(base)<2: base="PRJ"
        taken=set(Project.objects.filter(space=project.space_id).exclude(pk=project.pk).values_list("key",flat=True))
        project.key=next(k for k in (base+str(n or "") for n in range(len(taken)+2)) if k not in taken)
        tasks=Task.objects.filter(project=project)
        project.counter=tasks.aggregate(n=models.Max("pk"))["n"] or 0
        project.save(update_fields=["key","counter"])
        tasks.update(number=models.F("pk"),created=functions.Coalesce(models.Subquery(apps.get_model("workspace","TaskEvent").objects.filter(task=models.OuterRef("pk")).order_by("created").values("created")[:1]),models.F("updated")))
        tasks.filter(status="done").update(completed=models.F("updated"))
        # Board order was kept per column. Now one order serves the board and the backlog.
        for place,pk in enumerate(tasks.order_by("position","pk").values_list("pk",flat=True),1): tasks.filter(pk=pk).update(position=place)


class Migration(migrations.Migration):

    dependencies = [("workspace", "0014_work_items_and_help_desk")]

    operations = [migrations.RunPython(number, migrations.RunPython.noop)]
