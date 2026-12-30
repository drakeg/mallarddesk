"""Sends and fetches the help desks' email once, or again and again with --every."""
import time
from django.core.management.base import BaseCommand
from django.db import DatabaseError, connection
from workspace.mail import run

class Command(BaseCommand):
    help=__doc__
    def add_arguments(self,parser): parser.add_argument("--every",type=int,metavar="SECONDS",help="Keep going, with this pause between runs.")
    def handle(self,*args,every=None,**options):
        while True:
            try: run()
            except DatabaseError as problem:
                if not every: raise
                # The database may still be starting or about to be upgraded.
                self.stderr.write(f"Will try again: {problem}")
            if not every: return
            connection.close()
            time.sleep(max(every,10))
