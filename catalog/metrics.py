from collections import defaultdict
from django.conf import settings
from django.contrib.auth.models import User
from django.utils import timezone
from .models import Configuration, DataFile
from .storage import blob_path, get_profile

GROUPS = ("volume", "redundancy", "freshness", "quality")


def config():
    item, _ = Configuration.objects.get_or_create(pk=1)
    return item


def is_inactive(file, days, now):
    return bool(file.last_access and (now - file.last_access).total_seconds() >= days * 86400)


def calculate(owner=None, datasets=None):
    cfg = config()
    now = timezone.now()
    query = DataFile.objects.select_related("dataset__category", "dataset__owner").exclude(status="deleted")
    if owner:
        query = query.filter(dataset__owner=owner)
    if datasets is not None:
        query = query.filter(dataset__in=datasets)
    files = list(query.order_by("imported_at", "id"))
    total = sum(f.size for f in files)
    physical = sum(blob_path(f.id).stat().st_size for f in files if blob_path(f.id).exists())
    active = sum(f.size for f in files if f.status == "active")
    compressed = sum(f.compressed_size for f in files)
    groups = defaultdict(list)
    by_type, by_category, by_department = defaultdict(int), defaultdict(int), defaultdict(int)
    dark_ids, expired_ids, backup_ids, derived_ids, duplicate_ids = set(), set(), set(), set(), set()
    ages, rows = [], []
    quality = dict(rows=0, missing=0, invalid=0, anomaly=0, contradiction=0, affected=0)
    unknown_access = unknown_created = unprofiled = metadata_bad = 0
    recommendations = []
    for f in files:
        groups[f.sha256].append(f)
        by_type[f.kind] += f.size
        by_category[f.dataset.category.name] += f.size
        by_department[f.dataset.department or "Не указано"] += f.size
        if not f.last_access:
            unknown_access += 1
        elif is_inactive(f, cfg.dark_days, now):
            dark_ids.add(str(f.id))
        if f.created_at:
            age = max(0, (now - f.created_at).total_seconds() / 86400)
            ages.append(age)
            if age >= f.dataset.category.retention_days:
                expired_ids.add(str(f.id))
        else:
            unknown_created += 1
        if f.purpose == "backup":
            backup_ids.add(str(f.id))
        if f.purpose == "derived":
            derived_ids.add(str(f.id))
        bad_metadata = not all([f.dataset.authors.strip(), f.dataset.department.strip(),
                                f.dataset.subject.strip(), f.dataset.description.strip()])
        metadata_bad += bad_metadata
        profile = get_profile(f.id)
        if profile.get("verified"):
            for key in quality:
                quality[key] += profile["counts"].get(key, 0)
        else:
            unprofiled += 1
        rows.append({"file": str(f.id), "name": f.filename, "dataset": f.dataset_id,
                     "quality": round(100 * f.error_fraction, 2)})
        if bad_metadata or f.error_fraction:
            recommendations.append({"file": str(f.id), "dataset": f.dataset_id, "name": f.filename,
                "reason": "Заполнить описание и авторов или исправить ошибки CSV", "action": "quality", "bytes": 0})
    duplicate_groups = []
    for checksum, group in groups.items():
        if len(group) < 2:
            continue
        duplicate_groups.append({"sha256": checksum, "files": [
            {"id": str(f.id), "name": f.filename, "dataset": f.dataset_id} for f in group]})
        for f in group[1:]:
            duplicate_ids.add(str(f.id))
            recommendations.append({"file": str(f.id), "dataset": f.dataset_id, "name": f.filename,
                "reason": "Полная копия, сохранить первый экземпляр группы", "action": "delete", "bytes": f.size})
    for f in files:
        identifier = str(f.id)
        if identifier in expired_ids:
            recommendations.append({"file": identifier, "dataset": f.dataset_id, "name": f.filename,
                "reason": "Истёк срок хранения, требуется решение администратора", "action": "delete", "bytes": f.size})
        elif identifier in dark_ids and f.status == "active":
            recommendations.append({"file": identifier, "dataset": f.dataset_id, "name": f.filename,
                "reason": "Давно не использовался, проверить необходимость хранения", "action": "review", "bytes": 0})
    count = len(files)
    # Duplication and retention candidates overlap. Preserve one live member of every duplicate group.
    candidates = duplicate_ids | expired_ids
    for group in groups.values():
        if len(group) > 1 and all(str(f.id) in candidates for f in group):
            candidates.discard(str(group[0].id))
    for recommendation in recommendations:
        if recommendation["action"] == "delete" and recommendation["file"] not in candidates:
            recommendation.update(action="review", bytes=0,
                                  reason="Сохранить экземпляр группы до пересмотра срока хранения")
    saved = sum(f.size for f in files if str(f.id) in candidates)
    redundant_union = duplicate_ids | backup_ids | derived_ids
    stale_union = dark_ids | expired_ids
    problem_union = redundant_union | stale_union
    weight = cfg.weights or {key: 0.25 for key in GROUPS}
    scores = {
        "volume": min(1.0, max(0.0, (active - cfg.capacity_gb * 1e9) / (cfg.capacity_gb * 1e9))),
        "redundancy": sum(f.size for f in files if str(f.id) in redundant_union) / max(total, 1),
        "freshness": len(stale_union) / max(count, 1),
        "quality": (metadata_bad / max(count, 1) + quality["affected"] / max(quality["rows"], 1)) / 2,
    }
    index = round(100 * (1 - sum(weight[key] * scores[key] for key in GROUPS)), 2) if count else None
    total_cost = physical / 1e9 * cfg.price
    total_energy = physical / 1e9 * cfg.energy
    saved_physical = sum(blob_path(f.id).stat().st_size for f in files
                         if str(f.id) in candidates and blob_path(f.id).exists())
    problem_bytes = sum(blob_path(f.id).stat().st_size for f in files
                        if str(f.id) in problem_union and blob_path(f.id).exists())
    quality_fractions = {key: quality[key] / max(quality["rows"], 1)
                         for key in ("missing", "invalid", "anomaly", "contradiction", "affected")}
    backup_bytes = sum(p.stat().st_size for p in (settings.DATA_DIR / "backups").glob("*.backup")) if datasets is None else 0
    return {
        "quality_fractions": quality_fractions, "metadata_bad_fraction": metadata_bad / max(count, 1),
        "backup_storage_bytes": backup_bytes,
        "backup_cost": backup_bytes / 1e9 * cfg.price, "backup_energy": backup_bytes / 1e9 * cfg.energy,
        "method": "1.0", "at": now.isoformat(), "count": count, "users": User.objects.count(),
        "bytes": total, "physical_bytes": physical, "active_bytes": active,
        "compression_ratio": round(total / compressed, 3) if compressed else None,
        "by_type": dict(by_type), "by_category": dict(by_category), "by_department": dict(by_department),
        "duplicates": len(duplicate_ids), "duplicate_fraction": len(duplicate_ids) / max(count, 1),
        "backup_fraction": len(backup_ids) / max(count, 1), "derived_fraction": len(derived_ids) / max(count, 1),
        "dark": len(dark_ids), "dark_fraction": len(dark_ids) / max(count, 1),
        "expired": len(expired_ids), "expired_fraction": len(expired_ids) / max(count, 1),
        "average_age_days": round(sum(ages) / len(ages), 1) if ages else None,
        "max_age_days": round(max(ages), 1) if ages else None,
        "unknown_access": unknown_access, "unknown_created": unknown_created,
        "unprofiled": unprofiled, "metadata_bad": metadata_bad, "quality": quality,
        "scores": scores, "weights": weight, "index": index,
        "duplicate_groups": duplicate_groups, "recommendations": recommendations,
        "candidate_ids": sorted(candidates), "saving_bytes": saved, "saving_physical_bytes": saved_physical,
        "cost_month": total_cost, "energy_month": total_energy,
        "saving_cost": saved_physical / 1e9 * cfg.price, "saving_energy": saved_physical / 1e9 * cfg.energy,
        "problem_cost": problem_bytes / 1e9 * cfg.price, "problem_energy": problem_bytes / 1e9 * cfg.energy,
        "parameters": {"dark_days": cfg.dark_days, "capacity_gb": cfg.capacity_gb,
                       "price": cfg.price, "energy": cfg.energy, "source": cfg.coefficient_source},
    }
