import pytest

from app.core import secrets as sec
from app.core.config import settings


def test_secret_store_roundtrip_and_ciphertext(db):
    from app.models import SecretRecord

    store = sec.SecretStore(db)
    ref = store.put({"access_token": "tok-PLAINTEXT", "refresh_token": "r"})
    db.commit()
    assert b"PLAINTEXT" not in db.get(SecretRecord, ref).ciphertext
    assert store.get(ref)["access_token"] == "tok-PLAINTEXT"
    store.replace(ref, {"access_token": "new"})
    assert store.get(ref) == {"access_token": "new"}
    store.delete(ref)
    db.commit()
    with pytest.raises(KeyError):
        store.get(ref)


def test_wrong_key_cannot_decrypt(db, monkeypatch):
    from cryptography.fernet import Fernet

    blob = sec.encrypt_bytes(b"x")
    monkeypatch.setattr(settings, "token_encryption_key", Fernet.generate_key().decode())
    with pytest.raises(RuntimeError):
        sec.decrypt_bytes(blob)


def test_celery_tasks_registered_and_beat_schedule():
    import app.tasks.publishing_tasks  # noqa: F401  (a worker imports these via `include`)
    import app.tasks.research_tasks  # noqa: F401
    from app.tasks.celery_app import celery_app

    names = set(celery_app.tasks)
    assert {"publish_content", "dispatch_due_publications", "refresh_oauth_tokens", "run_research_job"} <= names
    assert celery_app.conf.task_acks_late is True
    assert {v["task"] for v in celery_app.conf.beat_schedule.values()} == {"dispatch_due_publications", "refresh_oauth_tokens"}
