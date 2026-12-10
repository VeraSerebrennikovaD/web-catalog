"""One pair of actionable employee requests for the supplied coursework data."""
from django.db import transaction
from .models import ActionRequest, AuditEvent, Source
from .permissions import role
from .services import audit, request_action
from .storage import read_file, workspace_lock

MARKER = "Примеры запросов подготовлены"
EXAMPLES = (
    ("archive", "months/air_quality_2004-06.csv",
     "Демонстрационный запрос: работа с наблюдениями за июнь завершена. Сохранить данные в архиве."),
    ("delete", "control/air_quality_reference_copy.csv", "Подтверждённая полная копия"),
)


def seed_request_examples():
    with workspace_lock(), transaction.atomic():
        completed = set(AuditEvent.objects.filter(action=MARKER).values_list("target", flat=True))
        if {action for action, _, _ in EXAMPLES}.issubset(completed):
            return 0
        source = Source.objects.filter(folder="uci_air_quality_v1").first()
        if source is None:
            return 0
        from .air_quality import load_manifest
        _, manifest = load_manifest()
        expected = {item["path"]: item for item in manifest["files"]}
        entries = {entry.relative_path: entry.file for entry in source.sourceentry_set.select_related(
            "file__dataset__owner__profile").filter(file__dataset__deleted_at__isnull=True).exclude(file__status="deleted")}
        created = 0
        for action, path, reason in EXAMPLES:
            file = entries.get(path)
            if action in completed or file is None or file.sha256 != expected[path]["sha256"]:
                continue
            owner = file.dataset.owner
            if role(owner) not in ("owner", "steward"):
                continue
            previous = ActionRequest.objects.filter(file=file, action=action).first()
            if previous:
                # Existing requests and decisions must not be duplicated by a demo.
                audit("system", MARKER, action, {"request": previous.pk, "existing": True})
                continue
            if action == "archive" and file.status != "active":
                continue
            raw = read_file(file)
            if action == "delete":
                keeper = entries.get(expected[path]["duplicate_of"])
                if keeper is None or keeper.pk == file.pk or keeper.sha256 != file.sha256 or read_file(keeper) != raw:
                    continue
                file.duplicate_confirmed = True
                file.save(update_fields=["duplicate_confirmed"])
            item = request_action(file, action, owner, reason)
            audit("system", MARKER, action, {"request": item.pk, "file": file.filename})
            created += 1
        return created
