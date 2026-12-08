import time
from django.core.management.base import BaseCommand
from django.db import connections
from catalog.services import retention_tick
from catalog.storage import workspace_lock


class Command(BaseCommand):
    help = "Run automatic retention checks every 60 seconds while the local server is open."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        while True:
            try:
                with workspace_lock():
                    try:
                        result = retention_tick()
                    finally:
                        connections.close_all()
                if any(result.values()):
                    self.stdout.write(str(result))
            except Exception as error:
                self.stderr.write(f"Проверка сроков не выполнена: {error}")
            if options["once"]:
                break
            time.sleep(60)
