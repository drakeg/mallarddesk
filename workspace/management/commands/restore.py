"""Makes a new workspace from a backup file. Workspaces that are already there stay as they are."""
import gzip
import json
import zlib
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from workspace.backup import Damaged, PIECE, begin, finish, give_up, receive

class Command(BaseCommand):
    help=__doc__
    def add_arguments(self,parser):
        parser.add_argument("file")
        parser.add_argument("--owner",required=True,metavar="USERNAME",help="The account that owns the new workspace.")
    def handle(self,*args,file,owner,**options):
        user=get_user_model().objects.filter(username=owner,is_active=True).first()
        if not user: raise CommandError("There is no such account.")
        job=None
        try:
            with gzip.open(file,"rt",encoding="utf-8",newline="\n") as rows:
                try: head=json.loads(rows.readline())
                except ValueError: raise Damaged("That isn't a MallardDesk backup.")
                job=begin(user,head)
                number=0
                while text:="".join(rows.readlines(PIECE)):
                    job=receive(job,number,text)
                    number+=1
            missing,space=job.state["missing"],job.space
            while not finish(job): pass
        except (Damaged,OSError,EOFError,UnicodeDecodeError,zlib.error) as problem:
            if job: give_up(job)
            raise CommandError(str(problem))
        self.stdout.write(f"“{space.name}” is restored: /spaces/{space.pk}/")
        if missing: self.stdout.write("Without an account here: "+", ".join(missing))
