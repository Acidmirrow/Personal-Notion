"""Повторное открытие базы не возвращает устаревшие фрагменты в поиск."""

from app.store import PageStore


def test_superseded_decision_is_readable_but_not_current(tmp_path):
    path = tmp_path / "notes.db"
    store = PageStore(path, "a")
    page = store.create(title="Решение", summary="Старыйсрок", tags=[], blocks=[
        {"type": "paragraph", "text": "Старыйсрок", "decision": {"superseded_by": "later"}},
        {"type": "task", "text": "Перепроверить сборку"},
    ])
    for reader in (store, PageStore(path, "a")):
        assert reader.get(page["id"]) == page
        assert not reader.retrieve("Старыйсрок")
        assert reader.retrieve("Перепроверить")[0]["page_id"] == page["id"]


def test_legacy_index_is_rebuilt_per_owner_without_changing_notes(tmp_path):
    path = tmp_path / "notes.db"
    first, second = PageStore(path, "a"), PageStore(path, "b")
    page = first.create(title="Проект", summary="Перенос", tags=[], blocks=[])
    second.create(title="Другой", summary="Маркериндекса", tags=[], blocks=[])
    with first._write() as db:
        db.execute("UPDATE notes_fts SET fragment='Маркериндекса' WHERE owner=?", (first.owner,))
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='fts_versions'").fetchone():
            db.execute("DELETE FROM fts_versions WHERE owner=?", (first.owner,))
    assert first.retrieve("Маркериндекса")
    refreshed = PageStore(path, "a")
    assert not refreshed.retrieve("Маркериндекса")
    assert refreshed.retrieve("Перенос")[0]["page_id"] == page["id"]
    assert refreshed.get(page["id"]) == page
    assert second.retrieve("Маркериндекса")
