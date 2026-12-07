import time
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from catalog.services import retention_tick
from catalog.storage import workspace_lock


class Command(BaseCommand):
    help = "Run automatic retention checks every 60 seconds while the local server is open."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        while True:
            try:
                close_old_connections()
                with workspace_lock():
                    result = retention_tick()
                if any(result.values()):
                    self.stdout.write(str(result))
            except Exception as error:
                self.stderr.write(f"Проверка сроков не выполнена: {error}")
            finally:
                close_old_connections()
            if options["once"]:
                break
            time.sleep(60)
