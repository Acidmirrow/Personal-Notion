import asyncio
import json
import logging
import os
from contextlib import closing
from functools import partial
from unittest.mock import patch

import httpx
import pytest

from app import butterfly
from app.privacy import redact
from app.settings import Settings
from app.store import PageStore


@pytest.mark.parametrize("escaped", [False, True])
def test_redact_json_pairs_preserves_adjacent_text(escaped):
    value = json.dumps('first "quoted", last \\')
    pairs = f'"PaSSword" : {value}, "api_key":{value}, "токен":12345'
    if escaped:
        pairs = json.dumps(pairs, ensure_ascii=False)[1:-1]
    text = 'До {' + pairs + '} после'
    assert redact(text) == 'До {[скрыто], [скрыто], [скрыто]} после'


def test_redact_keeps_existing_protections():
    text = ("test@example.invalid Bearer synthetic пароль:тест login=test token=test "
            "API-KEY=test sk-syntheticdemo oc_sk_syntheticdemo +1 (000) 000-0000")
    assert redact(text) == " ".join(["[скрыто]"] * 9)
    assert redact('Обсудить пароль и {"status": "в работе"}') == 'Обсудить пароль и {"status": "в работе"}'


def _truncated_event(escaped, trailing_slashes):
    prefix = 'Поставка задерживается на 3 дня '
    pair = json.dumps({"password": 'EventCanary "quoted" TailCanary\\rest'})
    if escaped:
        pair = json.dumps(pair)[1:-1]
    cut = pair.index('TailCanary') + len('TailCanary') + trailing_slashes
    padding = 'x' * (600 - len(prefix) - cut)
    event = (prefix + pair.replace('TailCanary', padding + 'TailCanary'))[:600]
    assert len(event) == 600 and event.endswith('TailCanary' + '\\' * trailing_slashes)
    return event


@pytest.mark.parametrize('event', [
    pytest.param('Поставка задерживается на 3 дня {"password": "test EventCanary"}', id='complete'),
    *(pytest.param(_truncated_event(escaped, count), id=f'escaped-{escaped}-slashes-{count}')
      for escaped in (False, True) for count in range(4 if escaped else 2)),
])
def test_json_password_never_reaches_butterfly_outputs(tmp_path, monkeypatch, caplog, event):
    caplog.set_level(logging.DEBUG)
    with patch.dict(os.environ, {
        "AI_BASE_URL": "https://test.invalid", "AI_MOCK": "0", "WATCHER_ENABLED": "0",
        "INBOX_DB_PATH": str(tmp_path / "privacy.db"),
    }, clear=True):
        settings = Settings.load()
    store = PageStore(settings.db_path, "test")
    page = store.create(
        title='Контракт {"password":"test TitleCanary"}',
        summary=r'Поставка {\"пароль\" : \"test SummaryCanary\"}', tags=[],
        blocks=[
            {"type": "task", "text": 'Сборка {"password" : "test TaskCanary"} · 2027-01-01'},
            {"type": "task", "text": r'Релиз {\"password\":\"test ReleaseCanary\"} · 2027-01-05'},
        ],
    )
    with closing(store._connect()) as db:
        indexed = [dict(row) for row in db.execute("SELECT title, fragment FROM notes_fts")]
    assert indexed
    requests = []

    def provider(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(provider)))
    data = butterfly.Analysis(pages=[page["id"]], event=event)
    result = asyncio.run(butterfly.analyze(data, store, settings))
    assert len(requests) == 1
    context = json.loads(requests[0]["messages"][-1]["content"])
    assert "задерживается" in context["event"] and "Поставка" in context["notes"][page["id"]][0]
    assert len(context["tasks"]) == 2 and "Контракт" in result["sources"][0]["title"]
    source, release = [node["id"] for node in result["nodes"]]
    plan = butterfly.Plan(
        versions=result["versions"], dates={n["id"]: n["due"] for n in result["nodes"]},
        source=source, release=release, links=[[source, release]], delay=result["delay"],
        bridge=1, event=result["event"],
    )
    preview = butterfly.preview(plan, store, settings)
    choice = next(s for s in preview["scenarios"] if s["key"] == "bridge")
    approval = butterfly.Approval(plan=plan, key="bridge", proof=choice["proof"],
                                  expires=preview["expires"], confirm=True)
    saved = butterfly.apply(approval, store, settings)
    receipt = store.get(saved["receipt"])
    assert receipt is not None and "задерживается" in receipt["summary"]
    hits = store.retrieve("задерживается")
    assert any(hit["page_id"] == receipt["id"] for hit in hits)
    events = store.list_ai_events()
    assert events[0]["kind"] == "butterfly"
    outputs = {"fts": indexed, "prompt": requests, "sources": result["sources"], "analysis": result,
               "preview": preview, "receipt": receipt, "search": hits, "logs": [events, caplog.text]}
    assert [name for name, value in outputs.items() if "Canary" in json.dumps(value)] == []
    expected = 'Поставка задерживается на 3 дня {[скрыто]' + ('}' if event.endswith('}') else '')
    assert redact(event) == context['event'] == expected
    assert expected in receipt['summary']
    assert not store.retrieve("TitleCanary SummaryCanary TaskCanary ReleaseCanary EventCanary")
