from django.core.management.base import BaseCommand, CommandError
from catalog.air_quality import import_air_quality


class Command(BaseCommand):
    help = "Import the prepared UCI Air Quality collection without replacing existing data."

    def add_arguments(self, parser):
        parser.add_argument("--owner", help="Логин существующего владельца данных")

    def handle(self, *args, **options):
        try:
            result = import_air_quality(options["owner"])
        except (ValueError, OSError) as error:
            raise CommandError(str(error)) from error
        self.stdout.write(self.style.SUCCESS(
            "UCI уже загружен. Существующие данные и изменения сохранены." if result["already_loaded"] else
            f"UCI загружен: {result['files']} файлов, {result['observations']} исходных наблюдений."
        ))
