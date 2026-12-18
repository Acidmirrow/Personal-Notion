import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.settings import Settings
from app.store import PageStore


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("WATCHER_ENABLED", "0")
    monkeypatch.setenv("AI_MOCK", "1")
    monkeypatch.setenv("INBOX_DB_PATH", str(tmp_path / "test.db"))
    from app import main

    db = PageStore(tmp_path / "notes.db", "test")
    monkeypatch.setattr(main, "settings", Settings.load())
    monkeypatch.setattr(main, "store", db)
    pages = []
    for title, summary, names in [
        ("Контракт", "API → Сайт → Релиз. API → Приложение → Релиз.", ["API", "Сайт", "Приложение"]),
        ("Запуск", "Релиз → Рассылка", ["Релиз", "Рассылка", "Бюджет"]),
    ]:
        tasks = [{"type": "task", "text": name + f" · 2027-01-0{n + 1 + 3 * len(pages)}"}
                 for n, name in enumerate(names)]
        pages.append(db.create(title=title, summary=summary, tags=[], blocks=tasks))
    with TestClient(main.app) as c:
        assert c.post("/api/butterfly/analyze", json={"pages": [pages[0]["id"]]}).status_code == 401
        main.app.dependency_overrides[main._require_auth] = lambda: "test"
        try:
            yield c, db, main, [p["id"] for p in pages]
        finally:
            main.app.dependency_overrides.clear()


def analyze(project):
    c, db, main, ids = project
    r = c.post("/api/butterfly/analyze", json={"pages": ids, "event": "Поставка API задерживается на 10 дней"})
    assert r.status_code == 200, r.text
    return r.json()


def test_links_have_sources_and_event_is_resolved(project):
    data = analyze(project)
    assert len(data["nodes"]) == 6 and len(data["edges"]) == 5
    assert all(e["quote"] and e["page"] in project[-1] for e in data["edges"])
    assert data["source"] == data["nodes"][0]["id"] and data["delay"] == 10
    assert data["release"] == data["nodes"][3]["id"] and data["mode"] == "mock"


def inputs(data):
    return dict(versions=data["versions"], dates={n["id"]: n["due"] for n in data["nodes"]},
                links=[[e["start"], e["end"]] for e in data["edges"]], source=data["source"],
                release=data["release"], delay=data["delay"], bridge=2, event=data["event"])


def test_fork_and_merge_are_not_double_counted(project):
    c, db, _, ids = project
    before = db.list_pages()
    plan = inputs(analyze(project))
    response = c.post("/api/butterfly/preview", json=plan)
    assert response.status_code == 200, response.text
    results = response.json()["scenarios"]
    assert [s["release_due"] for s in results] == ["2027-01-14", "2027-01-06", "2027-01-04"]
    assert [len(s["changes"]) for s in results] == [5, 5, 3]
    assert all(s["changes"][0]["after"] == "2027-01-11" for s in results)
    assert len(results[1]["extra"]) == 2 and len(results[2]["extra"]) == 1
    assert db.list_pages() == before
    for changes in ({"delay": 0}, {"links": []}, {"dates": {}},
                    {"links": plan["links"] + [[plan["release"], plan["source"]]]}):
        assert c.post("/api/butterfly/preview", json={**plan, **changes}).status_code == 422


def review(project, index=1):
    plan = inputs(analyze(project))
    preview = project[0].post("/api/butterfly/preview", json=plan).json()
    choice = preview["scenarios"][index]
    return dict(plan=plan, key=choice["key"], proof=choice["proof"], expires=preview["expires"], confirm=True)


@pytest.mark.parametrize("index", [0, 1, 2])
def test_approved_plan_edits_real_tasks_and_cannot_replay(project, index):
    c, db, main, ids = project
    before = db.list_pages()
    payload = review(project, index)
    send = lambda p: c.post("/api/butterfly/apply", json=p)
    assert send({**payload, "confirm": False}).status_code == 422
    assert send({**payload, "plan": {**payload["plan"], "delay": 12}}).status_code == 409
    assert send({**payload, "expires": 1}).status_code == 409
    assert db.list_pages() == before
    result = send(payload)
    assert result.status_code == 200, result.text
    assert send(payload).status_code == 409
    assert db.get(ids[0])["blocks"][0]["text"].endswith("2027-01-11")
    assert db.get(ids[1])["blocks"][0]["text"].endswith(["01-14", "01-06", "01-04"][index])
    assert db.get(ids[1])["blocks"][2]["text"] == "Бюджет · 2027-01-06"
    assert db.retrieve("задерживается") and len(db.list_pages()) == 3
    assert len(db.get(ids[0])["blocks"]) == [3, 5, 4][index]
    assert not PageStore(db.path, "someone-else").list_pages()


@pytest.mark.parametrize("with_task", [False, True])
def test_repeated_release_archives_history_but_not_tasks(project, with_task):
    c, db, _, _ = project

    def approve():
        response = c.post("/api/butterfly/apply", json=review(project, 0))
        assert response.status_code == 200, response.text
        return db.get(response.json()["receipt"])

    first = approve()
    original = first["blocks"][1]["decision"].copy()
    if with_task:
        task = {"type": "task", "id": "extra-task", "checked": False, "text": "Сверить накладную"}
        first["blocks"].append(task)
        with db._write() as conn:
            db._save(conn, first)
    other = PageStore(db.path, "other")
    foreign = other.create(title=first["title"], summary=first["summary"], tags=[], blocks=first["blocks"])
    second = approve()
    third = approve()
    assert other.get(foreign["id"]) == foreign
    for reopen in (False, True):
        store = PageStore(db.path, "test") if reopen else db
        for old, new in [(first, second), (second, third)]:
            archived = store.get(old["id"])
            assert archived is not None
            assert "Заменено" in archived["title"] and "Заменено" in archived["summary"]
            assert old["summary"] in archived["summary"]
            assert archived["blocks"][1]["decision"]["superseded_by"] == new["id"]
            assert archived["blocks"][1]["decision"]["status"] == "superseded"
            assert not store.retrieve("задерживается", page_ids=[old["id"]])
        history = store.get(first["id"])
        assert history is not None
        saved = history["blocks"][1]["decision"]
        assert all(saved[k] == v for k, v in original.items())
        assert {hit["page_id"] for hit in store.retrieve("задерживается")} == {third["id"]}
        if with_task:
            assert history["blocks"][-1] == task
            hits = store.retrieve("накладную", page_ids=[first["id"]])
            assert hits and all("2027-01-14" not in hit["fragment"] for hit in hits)


@pytest.mark.parametrize("count, flags, index", [
    (22, [False, False, False], 1),
    (23, [False, True, False], 1),
    (24, [False, True, True], 1),
    (24, [False, True, True], 2),
])
def test_extra_tasks_keep_project_analyzable(project, count, flags, index):
    c, db, _, ids = project
    more = db.create(title="Работы", summary="", tags=[], blocks=[
        {"type": "task", "text": f"Пункт {n}"} for n in range(count - 6)
    ] + [{"type": "task", "text": "Готово", "checked": True}])
    ids.append(more["id"])
    plan = inputs(analyze(project))
    preview = c.post("/api/butterfly/preview", json=plan).json()
    choice = preview["scenarios"][index]
    payload = dict(plan=plan, key=choice["key"], proof=choice["proof"], expires=preview["expires"], confirm=True)
    result = c.post("/api/butterfly/apply", json=payload)
    assert result.status_code == 200, result.text
    assert len(analyze(project)["nodes"]) == (count if flags[index] else 24)
    assert all(s["extra_in_receipt"] is flag for s, flag in zip(preview["scenarios"], flags, strict=True))
    if not flags[index]:
        assert len(db.list_pages()) == 4
        return
    receipt = db.get(result.json()["receipt"])
    assert not any(b["type"] == "task" for b in receipt["blocks"])
    tasks_page = db.get(receipt["blocks"][1]["decision"]["extra_page"])
    assert tasks_page["title"] == "Эффект бабочки · Дополнительные задачи"
    tasks = [b for b in tasks_page["blocks"] if b["type"] == "task"]
    assert [b["text"] for b in tasks] == [f"{e['text']} · {e['due']}" for e in choice["extra"]]
    assert plan["release"] in tasks[-1]["butterfly_after"]
    if index == 1:
        assert db.get(ids[0])["blocks"][1]["butterfly_after"] == [tasks[0]["id"]]
    reopened = PageStore(db.path, "test")
    assert reopened.retrieve("API", page_ids=[tasks_page["id"]])
    assert c.post("/api/butterfly/analyze", json={"pages": [*ids, tasks_page["id"]]}).status_code == 422


def test_stale_second_page_blocks_entire_write(project):
    c, db, main, ids = project
    payload = review(project)
    old = db.get(ids[0])
    db.remove(ids[1], db.get(ids[1])["updated_at"])
    assert c.post("/api/butterfly/apply", json=payload).status_code == 409
    assert db.get(ids[0]) == old and len(db.list_pages()) == 1


def test_live_contract_grounded_links_only(project, monkeypatch):
    import httpx
    c, db, main, ids = project
    monkeypatch.setattr(main, "settings", replace(main.settings, ai_mock=False))
    db.create(title="Вне проекта", summary="API скрытый текст", tags=[], blocks=[])
    pages = [db.get(i) for i in ids]
    a, b = [task["id"] for task in pages[0]["blocks"][:2]]
    r = pages[1]["blocks"][0]["id"]
    with db._write() as conn:
        pages[0]["summary"] = "Сайт ждёт API. Почта test@example.invalid"
        db._save(conn, pages[0])
    calls = []

    async def provider(self, url, **kwargs):
        calls.append(kwargs["json"])
        content = json.dumps({"edges": [
            {"start": a, "end": b, "page": ids[0], "quote": "Сайт ждёт API"},
            {"start": a, "end": r, "page": ids[0], "quote": "Нет в источнике"}],
            "advice": {"bridge": "Проверьте контракт на заглушке."}})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", provider)
    data = analyze(project)
    assert len(calls) == 1 and calls[0]["model"] == main.settings.ai_model
    prompt = json.dumps(calls, ensure_ascii=False)
    assert "скрытый текст" not in prompt and "example.invalid" not in prompt
    assert len(data["edges"]) == 2 and data["advice"]["bridge"]
    assert any(e["kind"] == "ai" and e["end"] == b for e in data["edges"])
    assert data["sources"] and all(s["page_id"] in ids for s in data["sources"])
    assert db.list_ai_events()[0]["kind"] == "butterfly"


def test_scope_and_expiry(project, monkeypatch):
    from app import butterfly
    c, db, main, ids = project
    foreign = PageStore(db.path, "other").create(title="other", summary="API", tags=[], blocks=[])
    assert c.post("/api/butterfly/analyze", json={"pages": [foreign["id"]]}).status_code == 404
    proposal = review(project)
    monkeypatch.setattr(butterfly.time, "time", lambda: proposal["expires"] + 2)
    assert c.post("/api/butterfly/apply", json=proposal).status_code == 409


def test_partial_selection_preserves_unseen_dependencies(project):
    c, db, _, ids = project
    p = db.get(ids[0])
    outside = db.get(ids[1])
    other = outside["blocks"][2]["id"]
    outside["blocks"][2]["text"] = "Бюджет · 2026-12-31"
    p["blocks"][0]["butterfly_after"] = [other]
    with db._write() as conn:
        db._save(conn, outside)
        db._save(conn, p)
    data = c.post("/api/butterfly/analyze", json={"pages": ids[:1], "event": "API на 2 дня"}).json()
    plan = inputs(data)
    plan["release"] = data["nodes"][1]["id"]
    preview = c.post("/api/butterfly/preview", json=plan).json()
    send = dict(plan=plan, key="shift", proof=preview["scenarios"][0]["proof"], expires=preview["expires"], confirm=True)
    assert c.post("/api/butterfly/apply", json=send).status_code == 200
    assert db.get(ids[0])["blocks"][0]["butterfly_after"] == [other]


@pytest.mark.parametrize("conflict", ["cycle", "predecessor", "successor"])
@pytest.mark.parametrize("late", [False, True])
def test_hidden_graph_conflicts_are_private_and_atomic(project, conflict, late):
    c, db, _, ids = project
    selected, outside = [db.get(i) for i in ids]
    source, release = selected["blocks"][:2]
    hidden = outside["blocks"][2]
    if conflict != "successor":
        source["butterfly_after"] = [hidden["id"]]
    hidden["text"] = "Бюджет · 2026-12-31"
    with db._write() as conn:
        db._save(conn, selected)
        db._save(conn, outside)
    plan = inputs(analyze((c, db, None, ids[:1])))
    plan.update(release=release["id"], links=[[source["id"], release["id"]]])
    if late:
        preview = c.post("/api/butterfly/preview", json=plan).json()
        assert hidden["id"] not in json.dumps(preview)
        payload = dict(plan=plan, key="shift", proof=preview["scenarios"][0]["proof"],
                       expires=preview["expires"], confirm=True)
    if conflict == "cycle":
        hidden.update(text="Бюджет", butterfly_after=[release["id"]])
    elif conflict == "predecessor":
        hidden["text"] = "Бюджет · 2027-01-21"
    else:
        hidden.update(text="Бюджет · 2027-01-07", butterfly_after=[source["id"]])
    with db._write() as conn:
        db._save(conn, outside)
    before = db.list_pages()
    if late:
        response = c.post("/api/butterfly/apply", json=payload)
        assert response.status_code == 409
    else:
        response = c.post("/api/butterfly/preview", json=plan)
        assert response.status_code == 422
    assert all(value not in response.text for value in (hidden["id"], ids[1], "Бюджет", "2027-01"))
    assert db.list_pages() == before


def test_closed_or_foreign_tasks_do_not_constrain_schedule(project):
    c, db, _, ids = project
    source = db.get(ids[0])["blocks"][0]["id"]
    task = {"type": "task", "text": "Внешняя · 2027-01-02", "butterfly_after": [source]}
    foreign = PageStore(db.path, "other")
    other = foreign.create(title="Вне проекта", summary="", tags=[], blocks=[task])
    closed = db.create(title="Закрытая", summary="", tags=[], blocks=[{**task, "checked": True}])
    assert c.post("/api/butterfly/apply", json=review(project, 0)).status_code == 200
    assert foreign.get(other["id"]) == other
    assert db.get(closed["id"]) == closed


def test_outside_parent_dates_are_not_editable(project):
    c, db, _, ids = project
    data = analyze(project)
    plan = inputs(data)
    budget = data["nodes"][-1]["id"]
    plan["links"].append([budget, plan["release"]])
    plan["dates"][budget] = "2027-01-01"
    assert c.post("/api/butterfly/preview", json=plan).status_code == 422


def test_stale_analysis_discarded_after_provider_returns(project, monkeypatch):
    c, db, main, ids = project
    from app import butterfly
    monkeypatch.setattr(main, "settings", replace(main.settings, ai_mock=False))

    async def late(*args, **kwargs):
        db.clear_chat_messages(workspace=True)
        return {"content": "{}"}

    monkeypatch.setattr(butterfly, "complete", late)
    result = c.post("/api/butterfly/analyze", json={"pages": ids, "event": "API на 2 дня"})
    assert result.status_code == 409 and "Рассылка" not in result.text


@pytest.mark.parametrize("index", [0, 1, 2])
def test_preview_names_all_saved_links_and_receipt_sources(project, index):
    c, db, _, ids = project
    proposal = review(project, index)
    plan = proposal["plan"]
    scenario = c.post("/api/butterfly/preview", json=plan).json()["scenarios"][index]
    result = c.post("/api/butterfly/apply", json=proposal).json()
    saved = [b for i in ids for b in db.get(i)["blocks"] if "butterfly_after" in b]
    extras = db.get(ids[0])["blocks"][3:]
    resolve = {f"new:{i}": b["id"] for i, b in enumerate(extras)}
    expected = {resolve.get(i, i): [resolve.get(p, p) for p in parents]
                for i, parents in scenario["dependencies"].items()}
    assert {b["id"]: b["butterfly_after"] for b in saved} == expected
    receipt = db.get(result["receipt"])["blocks"][1]["decision"]
    assert receipt["versions"] == plan["versions"] and receipt["confirmed"] is True
    assert receipt["source"] == plan["source"] and receipt["release"] == plan["release"]
