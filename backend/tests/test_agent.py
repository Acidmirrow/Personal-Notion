"""Проверки агента на временной базе без сетевых запросов."""
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.store import PageStore


def note(store, title="Орион", text="Релиз согласован на пятницу"):
    return store.create(title=title, summary=text, tags=["проект"], blocks=[
        {"type": "heading", "text": title}, {"type": "paragraph", "text": text},
        {"type": "task", "text": "Смета", "checked": False},
        {"type": "task", "text": "Дизайн", "checked": True},
    ])


def test_fts_scope_and_migration(tmp_path):
    path = tmp_path / "notes.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE pages (id TEXT PRIMARY KEY, title TEXT, summary TEXT, tags TEXT, blocks TEXT, created_at TEXT, updated_at TEXT, source TEXT)")
        db.execute("INSERT INTO pages VALUES ('old','Архив','Доклад','[]','[]','','','ai')")
    a = PageStore(path, "a")
    b = PageStore(path, "b")
    assert a.retrieve("доклад")[0]["page_id"] == "old"
    page = note(a)
    assert a.retrieve('когда «РЕЛИЗ»?')[0]["title"] == "Орион"
    assert a.retrieve('***') == []
    assert not b.retrieve("Орион") and not b.list_pages() and not b.get(page["id"])
    assert not a.retrieve("несуществующий")

@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_MOCK", "1")
    monkeypatch.setenv("WATCHER_ENABLED", "0")
    monkeypatch.setenv("INBOX_DB_PATH", str(tmp_path / "test.db"))
    from app import main
    from app.settings import Settings
    monkeypatch.setattr(main, "settings", Settings.load())
    monkeypatch.setattr(main, "store", PageStore(tmp_path / "owner.db", "a"))
    with TestClient(main.app) as client:
        assert client.delete("/api/workspace").status_code == 401
        main.app.dependency_overrides[main._require_auth] = lambda: "a"
        try:
            yield client, main.store
        finally:
            main.app.dependency_overrides.clear()


def test_page_responses_mask_before_event_selection_without_editing_sources(api, monkeypatch):
    from app import main

    client, db = api
    title = 'Проект {"password":"TitleCanary"}'
    text = 'Поставка ' + 'x' * 545 + ' {"password":"BodyCanary ' + 'y' * 150 + '"}'
    page = note(db, title, text)
    db.add_chat_exchange(title, text)
    seen = []
    original = main.enrich_cached

    async def capture(value, *args):
        seen.append(value)
        return await original(value, *args)

    monkeypatch.setattr(main, 'enrich_cached', capture)
    payload = {"title": title, "text": text}
    responses = [client.get('/api/pages'), client.get('/api/pages/' + page['id']),
                 client.post('/api/pages', json=payload), client.post('/api/pages/bulk', json={'pages': [payload]}),
                 client.get('/api/chat/history')]
    assert all(r.status_code == 200 for r in responses)
    assert [r.request.url.path for r in responses if 'Canary' in r.text] == []
    assert len(seen) == 2 and all('Canary' not in s for s in seen)
    visible = responses[0].json()['pages'][0]
    assert '[скрыто]' in visible['title'] and '[скрыто]' in visible['summary']
    assert visible['updated_at'] == page['updated_at'] and db.get(page['id']) == page


def test_manual_delete_and_reset(api):
    client, db = api
    other = PageStore(db.path, "b")
    keep = note(other)
    other.add_chat_exchange("Вопрос", "Ответ")
    one, two = note(db), note(db, "Вторая")
    db.add_chat_exchange("Вопрос", "Ответ")
    task = one["blocks"][2]
    path = f'/api/pages/{one["id"]}/tasks/{task["id"]}'
    assert client.delete(path).status_code == 422
    def remove(path, version):
        return client.request("DELETE", path, json={"confirm": True, "version": version})
    assert remove(path, one["updated_at"]).status_code == 200
    assert [b["text"] for b in db.get(one["id"])["blocks"] if b["type"] == "task"] == ["Дизайн"]
    assert remove('/api/pages/'+one['id'], one['updated_at']).status_code == 409
    assert remove('/api/pages/'+two['id'], two['updated_at']).status_code == 200
    assert not db.get(two['id']) and not db.retrieve("Смета")
    assert client.request("DELETE", "/api/workspace", json={"confirm":False}).status_code == 422
    assert db.list_pages() and db.list_chat_messages()
    assert client.request("DELETE", "/api/workspace", json={"confirm":True}).status_code == 200
    assert not db.list_pages() and not db.retrieve("Орион") and not db.list_chat_messages()
    assert other.get(keep['id']) and other.list_chat_messages()


def call(name, **args):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": "call_" + name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
    ]}


def scripted(monkeypatch, *turns):
    """Тестовый транспорт вместо внешнего провайдера; инструменты и БД настоящие."""
    from dataclasses import replace
    import httpx
    from app import main
    monkeypatch.setattr(main, "settings", replace(main.settings, ai_mock=False))
    requests = []
    async def post(self, url, json, headers):
        requests.append(json_copy(json))
        turn = turns[len(requests)-1]
        if isinstance(turn, str):
            turn = {"role": "assistant", "content": turn}
        return httpx.Response(200, json={"choices": [{"message": turn}]}, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    return requests


def json_copy(data):
    return json.loads(json.dumps(data))


def send(client, msg):
    response = client.post("/api/chat", json={"message":msg})
    assert response.status_code == 200
    return response.json()


def test_chain_and_rag(api, monkeypatch):
    client, db = api
    page = note(db)
    note(db, "Вторая", "Другой проект")
    requests = scripted(monkeypatch, call("search_pages", query="Орион"),
                        call("count_tasks", page_ids=[page["id"]], checked=False), "Открыта одна задача.",
                        call("rag_search", query="релиз"), "В пятницу.")
    result = send(client, "Найди Орион и посчитай открытые задачи")
    assert result["tools"] == ["search_pages", "count_tasks"]
    assert requests[0]["tool_choice"] == "auto"
    names = {tool["function"]["name"] for tool in requests[0]["tools"]}
    assert not any("delete" in n or "confirm" in n for n in names)
    assert all(r["model"] == "deepseek-v4.1-flash" for r in requests)
    assert requests[1]["messages"][-1]["role"] == "tool"
    assert page["id"] in requests[1]["messages"][-1]["content"]
    assert json.loads(requests[2]["messages"][-1]["content"])["count"] == 1
    result = send(client, "Когда релиз?")
    assert result["sources"][0]["page_id"] == page["id"]
    assert "пятницу" in requests[-1]["messages"][-1]["content"]
    assert db.list_chat_messages()[-1]["sources"] == result["sources"]


def test_tool_failure_and_missing_details(api, monkeypatch):
    client, db = api
    note(db)
    scripted(monkeypatch, call("update_page", title="Новое"), call("get_page", page_id="missing"),
             call("delete_page", page_id="123"))
    assert "?" in send(client, "Переименуй заметку")["reply"]
    assert "не найден" in send(client, "Открой отсутствующую страницу")["reply"].lower()
    assert "недоступ" in send(client, "Вызови удаление")["reply"].lower()
    assert len(db.list_pages()) == 1


def decide(client, action, approve=True, **extra):
    return client.post("/api/chat/decision", json={"id":action["id"], "approve":approve, **extra})


def test_approval_is_exact_single_use_and_shared(api, monkeypatch):
    client, db = api
    page = note(db)
    task = page["blocks"][2]
    requests = scripted(monkeypatch, call("get_page", page_id=page["id"]),
                        call("update_task", page_id=page["id"], task_id=task["id"], checked=True), "Готово.")
    action = send(client, "Отметь Смету выполненной в Орион")["action"]
    assert "Смета" in action["preview"] and not db.get(page["id"])["blocks"][2]["checked"]
    assert client.get("/api/chat/history").json()["messages"][-1]["action"] == action
    assert decide(client, action, page_id="another").status_code == 422
    assert decide(client, action).status_code == 200
    assert "Готово." in db.list_chat_messages()[-1]["content"]
    assert requests[-1]["messages"][-1]["role"] == "tool"
    assert json.loads(requests[-1]["messages"][-1]["content"])["applied"]
    assert db.get(page["id"])["blocks"][2]["checked"]
    assert decide(client, action).status_code == 409
    assert not any(m.get("action") for m in db.list_chat_messages())


def test_cancel_stale_and_reset(api, monkeypatch):
    client, db = api
    page = note(db)
    scripted(monkeypatch, call("create_page", title="Атлас", text="План"),
             call("get_page", page_id=page["id"]), call("add_task", page_id=page["id"], text="Подготовка"),
             call("create_page", title="Атлас", text="План"))
    action = send(client, "Создай заметку Атлас с текстом План")["action"]
    assert decide(client, action, False).status_code == 200
    assert decide(client, action).status_code == 409 and len(db.list_pages()) == 1
    stale = send(client, "Добавь Подготовка в Орион")["action"]
    db.remove(page["id"], page["updated_at"], page["blocks"][2]["id"])
    assert decide(client, stale).status_code == 409
    action = send(client, "Создай заметку Атлас с текстом План")["action"]
    old = db.generation()
    db.clear_chat_messages(workspace=True)
    assert decide(client, action).status_code == 409 and not db.list_pages()
    from app.store import Conflict
    with pytest.raises(Conflict):
        db.add_chat_exchange("Запрос", "Ответ", generation=old)


def test_offline_roundtrip_and_expiry(api, monkeypatch):
    client, db = api
    page = note(db)
    answer = send(client, "Найди «Орион» и посчитай открытые задачи")
    assert answer["tools"] == ["search_pages", "count_tasks"] and "1" in answer["reply"]
    assert "?" in send(client, "Переименуй заметку")["reply"]
    assert send(client, "Когда релиз?")["sources"][0]["page_id"] == page["id"]
    action = send(client, "Создай заметку «Планы»: Черновик")["action"]
    assert len(db.list_pages()) == 1
    assert decide(client, action).json()["page"]["title"] == "Планы"
    action = send(client, "Переименуй «Планы» в «Архив»")["action"]
    assert decide(client, action).status_code == 200 and db.retrieve("Архив")
    assert not db.retrieve("Планы")
    action = send(client, "Добавь задачу «Отчёт» в «Архив»")["action"]
    assert decide(client, action).status_code == 200 and db.retrieve("Отчёт")
    action = send(client, "Отметь задачу «Отчёт» в «Архив» выполненной")["action"]
    assert decide(client, action).json()["page"]["blocks"][-1]["checked"]
    action = send(client, "Создай заметку «Истекла»: Черновик")["action"]
    with db._write() as conn:
        conn.execute("UPDATE proposals SET expires=0")
    assert decide(client, action).status_code == 409
    assert not db.retrieve("Истекла")
    def fail(*args):
        raise sqlite3.OperationalError("private-detail")
    monkeypatch.setattr(db, "retrieve", fail)
    reply = send(client, "Когда релиз?")["reply"]
    assert "недоступен" in reply and "private-detail" not in reply


def test_filter_and_edits(api, monkeypatch):
    client, db = api
    page = note(db)
    requests = scripted(monkeypatch, call("filter_pages", tag="проект", created_from="2000-01-01"),
                        call("count_tasks", previous_results=True), "Всего две задачи.",
                        call("get_page", page_id=page["id"]),
                        call("update_page", page_id=page["id"], text="Подготовка", tags=["Новый"]), "Готово.")
    send(client, "Сколько задач в заметках с тегом проект?")
    assert json.loads(requests[2]["messages"][-1]["content"])["count"] == 2
    action = send(client, "Измени текст на Подготовка и тег на Новый в Орион")["action"]
    assert "Подготовка" in action["preview"] and "Новый" in action["preview"]
    assert db.retrieve("релиз")
    assert decide(client, action).status_code == 200
    assert not db.retrieve("релиз") and db.retrieve("Подготовка")
    assert len(db.get(page["id"])["blocks"]) == 4


def test_bulk_create_pages_and_add_tasks(api, monkeypatch):
    client, db = api
    page = note(db)
    scripted(
        monkeypatch,
        call(
            "create_pages",
            pages=[
                {"title": "План A", "text": "Первый текст", "tags": ["проект"], "tasks": ["Задача A1", "Задача A2"]},
                {"title": "План B", "text": "Второй текст", "tags": ["идеи"], "tasks": ["Задача B1"]},
            ],
        ),
        "Создано.",
        call("get_page", page_id=page["id"]),
        call("add_tasks", page_id=page["id"], tasks=["Новая 1", "Новая 2"]),
        "Добавлено.",
    )
    action = send(client, "Создай две заметки")["action"]
    assert "План A" in action["preview"] and "План B" in action["preview"]
    assert len(db.list_pages()) == 1
    assert decide(client, action).status_code == 200
    titles = {item["title"] for item in db.list_pages()}
    assert {"План A", "План B"} <= titles
    action = send(client, "Добавь две задачи в Орион")["action"]
    assert "Новая 1" in action["preview"] and "Новая 2" in action["preview"]
    assert decide(client, action).status_code == 200
    task_texts = [b["text"] for b in db.get(page["id"])["blocks"] if b["type"] == "task"]
    assert "Новая 1" in task_texts and "Новая 2" in task_texts


def test_bulk_pages_endpoint(api):
    client, db = api
    response = client.post(
        "/api/pages/bulk",
        json={
            "pages": [
                {"text": "Заметка A\nЗадача: Сделать A"},
                {"text": "Заметка B\nЗадача: Сделать B"},
            ]
        },
    )
    assert response.status_code == 200
    pages = response.json()["pages"]
    assert [item["title"] for item in pages] == ["Заметка A", "Заметка B"]
    assert all(any(b["type"] == "task" for b in item["blocks"]) for item in pages)


def test_ambiguity_and_invented_writes(api, monkeypatch):
    client, db = api
    page = note(db)
    note(db)
    scripted(monkeypatch, call("search_pages", query="Орион"), call("get_page", page_id=page["id"]),
             call("update_page", page_id=page["id"], title="План"), "Заметку удалил.")
    response = send(client, "Переименуй Орион в План")
    assert not response["action"] and "?" in response["reply"]
    assert "вручную" in send(client, "Удали заметку Орион")["reply"]
    assert len(db.list_pages()) == 2


def test_deleted_task_leaves_index_and_does_not_duplicate_body(api):
    client, db = api
    page = client.post("/api/pages", json={"text":"Встреча\nПлан\nЗадача: Метрика"}).json()["page"]
    assert db.retrieve("Метрика")
    db.remove(page["id"], page["updated_at"], page["blocks"][-1]["id"])
    assert not db.retrieve("Метрика")


def test_delete_legacy_mock_task_cleans_only_exact_marked_copy(tmp_path):
    db = PageStore(tmp_path / "notes.db", "a")
    summary = "План Задача: План продаж Задача: Метрика"
    page = db.create(title="Встреча", summary=summary, tags=[], blocks=[
        {"type": "heading", "text": "Встреча"}, {"type": "paragraph", "text": summary},
        {"type": "task", "text": "План"}, {"type": "task", "text": "Метрика"},
    ])
    assert db.retrieve("Метрика")
    db.remove(page["id"], page["updated_at"], page["blocks"][-1]["id"])
    assert not db.retrieve("Метрика")
    page = db.get(page["id"])
    assert page is not None
    db.remove(page["id"], page["updated_at"], page["blocks"][-1]["id"])
    saved = db.get(page["id"])
    assert saved is not None
    assert saved["summary"] == saved["blocks"][1]["text"] == "План Задача: План продаж"
    assert db.retrieve("План")


def test_safe_validation_and_no_replay_after_failure(api, monkeypatch):
    client, db = api
    response = client.post("/api/chat/decision", json={"id":"private-detail", "approve":True})
    assert response.status_code == 422 and "private-detail" not in response.text
    scripted(monkeypatch, call("create_page", title="Атлас", text="План"), "Запись добавлена.")
    action = send(client, "Создай заметку Атлас с текстом План")["action"]
    from app.store import Conflict
    with pytest.raises(Conflict):
        PageStore(db.path, "b").decide(action["id"], True)
    from app import agent
    async def unavailable(*args, **kwargs):
        raise RuntimeError("private-detail")
    monkeypatch.setattr(agent, "complete", unavailable)
    assert decide(client, action).status_code == 200 and len(db.list_pages()) == 1
    assert decide(client, action).status_code == 409
    assert "private-detail" not in str(db.list_chat_messages())


def test_rag_short_context_and_duplicate_confirmation(api):
    from concurrent.futures import ThreadPoolExecutor
    from app.store import Conflict
    client, db = api
    for n in range(12):
        note(db, f"Тема {n}", "Условия " * 400)
    hits = db.retrieve("Условия")
    assert 0 < len(hits) <= 4 and max(len(r["fragment"]) for r in hits) <= 600
    action = send(client, "Создай заметку «Готово»: Итог")["action"]
    def apply(_):
        try:
            db.decide(action["id"], True)
            return True
        except Conflict:
            return False
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(apply, range(2))) == 1
    assert len(db.list_pages()) == 13


def test_scope_and_history_budget(api, monkeypatch):
    client, db = api
    for n in range(10):
        db.add_chat_exchange(str(n)*2500, "старое сообщение")
    requests = scripted(monkeypatch, "Что именно нужно изменить?")
    send(client, "Измени заметку")
    history = requests[0]["messages"][1:-1]
    assert len(history) == 8 and all(len(m["content"]) <= 1500 for m in history)
    assert not any(m["content"].startswith("0") for m in history)
    assert not PageStore(db.path, "b").list_chat_messages()


def test_stored_sources_redact_and_keep_provenance(api, monkeypatch):
    client, db = api
    page = note(db, text="Встреча в пятницу. Почта: person@example.invalid")
    requests = scripted(monkeypatch, call("rag_search", query="Встреча"), "В пятницу.")
    answer = send(client, "Когда встреча?")
    assert "example.invalid" not in requests[-1]["messages"][-1]["content"]
    assert "example.invalid" not in str(db.list_chat_messages())
    assert answer["sources"][0]["updated_at"] == page["updated_at"]


def test_model_cannot_claim_unconfirmed_change(api, monkeypatch):
    client, db = api
    scripted(monkeypatch, "Готово, я создал заметку.")
    answer = send(client, "Создай заметку")
    assert "?" in answer["reply"] and not answer["action"] and not db.list_pages()
