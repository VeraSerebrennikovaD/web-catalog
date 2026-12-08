"""Encrypted files and document profiles share the application's workspace lock."""
import gzip
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
from cryptography.fernet import Fernet
from django.conf import settings
from filelock import FileLock
from tinydb import TinyDB, Query
from tinydb.storages import Storage


@lru_cache(maxsize=16)
def _workspace_lock(path):
    # Reuse the lock for nested operations, including migrations after restoring an older backup.
    return FileLock(path, timeout=60)


def workspace_lock():
    return _workspace_lock(str(settings.DATA_DIR / "workspace.lock"))


def cipher():
    path = settings.DATA_DIR / "encryption.key"
    if not path.exists():
        try:
            with path.open("xb") as stream:
                stream.write(Fernet.generate_key())
            path.chmod(0o600)
        except FileExistsError:
            pass
    return Fernet(path.read_bytes().strip())


def atomic_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def blob_path(file_id):
    return settings.DATA_DIR / "files" / (str(file_id) + ".enc")


def decode_blob(encrypted):
    payload = cipher().decrypt(encrypted)
    if payload.startswith(b"SCAT1\0gzip\0"):
        return gzip.decompress(payload[11:])
    if payload.startswith(b"SCAT1\0plain\0"):
        return payload[12:]
    return payload


def read_file(file):
    raw = decode_blob(blob_path(file.id).read_bytes())
    if digest(raw) != file.sha256:
        raise ValueError("Контрольная сумма файла не совпадает. Восстановите файл из копии.")
    return raw


class EncryptedStorage(Storage):
    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        if not self.path.exists():
            return None
        return json.loads(cipher().decrypt(self.path.read_bytes()))

    def write(self, data):
        atomic_write(self.path, cipher().encrypt(json.dumps(data, ensure_ascii=False).encode()))


def profile_store():
    return TinyDB(settings.DATA_DIR / "profiles.enc", storage=EncryptedStorage)


def get_profile(file_id):
    with profile_store() as store:
        return store.get(Query().file_id == str(file_id)) or {}


def put_profile(file_id, data):
    with profile_store() as store:
        store.upsert(dict(data, file_id=str(file_id)), Query().file_id == str(file_id))


def remove_profile(file_id):
    with profile_store() as store:
        store.remove(Query().file_id == str(file_id))
