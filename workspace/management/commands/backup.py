"""Writes each workspace to a backup file of its own. Run it from a scheduler to have backups made by themselves."""
import gzip
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from workspace.backup import file_name, whole
from workspace.models import Restore, Space

class Command(BaseCommand):
    help=__doc__
    def add_arguments(self,parser):
        parser.add_argument("folder",help="Where the files go.")
        parser.add_argument("--workspace",type=int,metavar="ID",help="Only this one. Its number is in its address, /spaces/<ID>/.")
    def handle(self,*args,folder,workspace=None,**options):
        spaces=Space.objects.exclude(pk__in=Restore.objects.values("space")).order_by("pk")
        if workspace: spaces=spaces.filter(pk=workspace)
        if not spaces: raise CommandError("There is no such workspace.")
        Path(folder).mkdir(parents=True,exist_ok=True)
        for space in spaces:
            path=Path(folder)/f"{space.pk}-{file_name(space)}"
            part=path.with_suffix(".part")
            # A file with the real name is always complete.
            with gzip.open(part,"wt",encoding="utf-8",newline="\n") as out:
                for text in whole(space): out.write(text)
            part.replace(path)
            self.stdout.write(str(path))
