"""AI_MOCK=1: ограниченные русские команды для локальной проверки без LLM.
Инструменты, чтение фрагментов, подтверждения и запись работают с настоящей БД.
"""
import json
import re


def _call(name, **args):
    return {"tool_calls": [{"id": "offline_" + name, "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args)}}]}


def respond(messages):
    text = next(m["content"] for m in reversed(messages) if m["role"] == "user").strip()
    cmd = text.casefold()
    names = re.findall(r'[«"]([^»"]+)[»"]', text)
    last = messages[-1]
    result = json.loads(last["content"]) if last["role"] == "tool" else {}
    count = "посчитай" in cmd or "сколько" in cmd
    task = cmd.startswith(("добавь", "отметь"))
    edit = task or cmd.startswith("переименуй")
    checked = False if re.search("открыт|незаверш|невыполн", cmd) else True if "выполн" in cmd else None
    if "requests" in result and "error_rate" in result:
        return {"content": (
            f'Мониторинг за {result.get("period", "24h")}: запросов {result["requests"]}, '
            f'ошибок {result["errors"]} ({float(result["error_rate"]) * 100:.1f}%), '
            f'расход ${float(result["cost_usd"]):.4f}, токенов {result["total_tokens"]}.'
        )}
    if "count" in result:
        return {"content": f'Количество задач: {result["count"]}.'}
    if "sources" in result:
        return {"content": "По заметкам:\n" + "\n".join(r["fragment"] for r in result["sources"])}
    if "pages" in result:
        pages = result["pages"]
        if count:
            return _call("count_tasks", previous_results=True, checked=checked)
        if not pages:
            return {"content": "Заметки не найдены. Уточните название?"}
        if edit:
            if len(pages) != 1:
                return {"content": "Нашёл несколько заметок. Какую из них изменить?"}
            return _call("get_page", page_id=pages[0]["id"])
        return {"content": "Найдено: " + ", ".join(p["title"] for p in pages)}
    if "id" in result:
        if cmd.startswith("добавь"):
            return _call("add_task", page_id=result["id"], text=names[0])
        if cmd.startswith("отметь"):
            found = [t for t in result["tasks"] if t["text"].casefold() == names[0].casefold()]
            if len(found) != 1 or checked is None:
                return {"content": "Уточните задачу и её новый статус?"}
            return _call("update_task", page_id=result["id"], task_id=found[0]["id"], checked=checked)
        return _call("update_page", page_id=result["id"], title=names[1])
    if cmd.startswith(("удали", "очисти")):
        return {"content": "Удаление доступно только вручную."}
    if cmd.startswith("создай"):
        if not names or not text.partition(":")[2].strip():
            return {"content": "Как назвать заметку и какой текст записать?"}
        return _call("create_page", title=names[0], text=text.partition(":")[2].strip())
    if edit and len(names) != 2:
        return {"content": "Уточните название заметки и изменение. Что именно нужно сделать?"}
    if "мониторинг" in cmd or "что с сервисом" in cmd or "что сломал" in cmd or "ошибк" in cmd or "расход" in cmd:
        return _call("monitoring_summary", period="24h")
    if "тег" in cmd and names:
        return _call("filter_pages", tag=names[0])
    if edit or cmd.startswith("найди") or (count and names):
        query = names[1 if task else 0] if names else text[5:].strip()
        return _call("search_pages", query=query)
    if count:
        return _call("count_tasks", checked=checked)
    return _call("rag_search", query=text)
