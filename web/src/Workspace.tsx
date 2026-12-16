import { useEffect, useRef, useState } from "react";
import { AI_MODEL, ApiError, ChatMessage, InboxClient, InboxPage } from "@ai-inbox/shared";
import "./workspace.css";

const labels: Record<string, string> = {
  search_pages: "Поиск", filter_pages: "Фильтр", get_page: "Чтение заметки",
  count_tasks: "Подсчёт задач", rag_search: "Поиск по тексту", create_page: "Новая заметка",
  create_pages: "Новые заметки", update_page: "Правка заметки", add_task: "Новая задача",
  add_tasks: "Новые задачи", update_task: "Правка задачи",
};

type Props = {
  api: InboxClient;
  mobile?: boolean;
  selected: InboxPage | null;
  busy: boolean;
  onPages: (items: InboxPage[], focus?: string) => void;
  onReset: () => void;
};

type Target = { all: true } | { all: false; page: InboxPage; taskId?: string; title: string };

export function Workspace({ api, mobile, selected, busy, onPages, onReset }: Props) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [reviewId, setReviewId] = useState<string>();
  const [input, setInput] = useState("");
  const [working, setWorking] = useState("");
  const [error, setError] = useState("");
  const [taskId, setTaskId] = useState("");
  const [target, setTarget] = useState<Target | null>(null);
  const log = useRef<HTMLDivElement>(null);
  const request = useRef(0);
  const last = messages.at(-1);
  const action = last?.action;
  const locked = Boolean(working) || busy;
  const tasks = selected?.blocks.filter(b => b.type === "task") ?? [];
  const task = tasks.find(t => t.id === taskId);
  useEffect(() => { setTaskId(""); }, [selected?.id, selected?.updated_at]);
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [last?.id, last?.content, messages.length]);

  const sync = async (focus?: string) => {
    const seq = ++request.current;
    const [history, pages] = await Promise.all([api.chatHistory(), api.listPages()]);
    if (seq !== request.current) return;
    const nextId = history.at(-1)?.action?.id;
    setReviewId(previous => nextId ? previous ?? nextId : undefined);
    setMessages(history);
    onPages(pages, focus);
  };
  useEffect(() => {
    if (locked) return;
    let stopped = false;
    let timer: number | undefined;
    const refresh = async () => {
      try {
        await sync();
      } catch {
        if (!stopped) setError("Не удалось обновить данные. Проверьте соединение.");
      } finally {
        if (!stopped) timer = window.setTimeout(refresh, 4000);
      }
    };
    void refresh();
    return () => { stopped = true; request.current++; window.clearTimeout(timer); };
  }, [api, locked]);

  const execute = async (label: string, operation: () => Promise<string | undefined>) => {
    if (locked) return;
    request.current++;
    setWorking(label);
    setError("");
    try {
      const focus = await operation();
      await sync(focus);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Не удалось получить ответ сервера. Проверьте состояние перед повтором.");
    } finally {
      setWorking("");
    }
  };
  const send = () => {
    const text = input.trim();
    if (!text || locked || action || target) return;
    setInput("");
    setMessages(items => [...items, { role: "user", content: text }]);
    void execute("Ищу ответ…", async () => { await api.chat(text); return undefined; });
  };
  const decide = (approve: boolean) => {
    if (!action || reviewId !== action.id) return;
    void execute(approve ? "Сохраняю…" : "Отменяю…", async () => {
      const result = await api.decide(reviewId, approve);
      return result.page?.id;
    });
  };
  const remove = () => {
    if (!target) return;
    setTarget(null);
    void execute("Удаляю…", async () => {
      if (target.all) {
        await api.deleteAll();
        setMessages([]);
        setInput("");
        onReset();
      } else {
        await api.deleteItem(target.page, target.taskId);
      }
      return undefined;
    });
  };

  return <>
    <section className={mobile ? "m-card" : "ai-chat"}>
      <div className={mobile ? "m-section-head" : "ai-head"}>
        <strong>Помощник Personal Notion</strong>
        <span className={mobile ? "m-chip" : "model-pill"}>{AI_MODEL}</span>
      </div>
      <div ref={log} className={mobile ? "m-chat-log" : "chat-log"} aria-live="polite">
        {!messages.length && <p className={mobile ? "m-muted" : "chat-empty"}>
          Спросите о заметках или попросите добавить задачу. Перед записью я покажу изменения.
        </p>}
        {messages.map((m, i) => <div key={m.id ?? `local-${i}`} className={`${mobile ? "m-message" : "chat-message"} ${m.role}`}>
          <span>{m.role === "user" ? "Вы" : "Помощник"}</span>
          <p>{m.content}</p>
          {!!m.tools?.length && <div className="agent-steps">{m.tools.map(t => labels[t] ?? "Недоступный инструмент").join(" → ")}</div>}
          {!!m.sources?.length && <details className="agent-sources">
            <summary>Источники · {m.sources.length}</summary>
            {m.sources.map((s, j) => <blockquote key={`${s.page_id}-${j}`}><b>{s.title}</b><p>{s.fragment}</p></blockquote>)}
          </details>}
        </div>)}
      </div>
      {action && reviewId !== action.id ? <div key={`review-${action.id}`} className="agent-confirm">
        <p>Предложение изменилось в другом окне. Проверьте его заново.</p>
        <button disabled={locked || !!target} onClick={() => setReviewId(action.id)}>Показать новое предложение</button>
      </div> : action ? <div key={action.id} className="agent-confirm">
        <strong>Подтвердите изменение</strong><p>{action.preview}</p>
        <button disabled={locked || !!target} onClick={() => decide(true)}>Подтвердить</button>
        <button disabled={locked || !!target} onClick={() => decide(false)}>Отменить</button>
      </div> : <form className={mobile ? "m-row" : "chat-input-row"} onSubmit={e => { e.preventDefault(); send(); }}>
        <input aria-label="Сообщение помощнику" value={input} maxLength={8000} onChange={e => setInput(e.target.value)} placeholder="Спросите о заметках…" />
        <button className={mobile ? "m-primary m-send" : "primary"} aria-label="Отправить" disabled={locked || !!target || !input.trim()}>{mobile ? "→" : "Отправить"}</button>
      </form>}
      {working && <p className="agent-steps" role="status">{working}</p>}
      {error && <p className={mobile ? "m-error" : "error"} role="alert">{error}</p>}
    </section>
    <section className="manual-delete" aria-label="Ручное удаление">
      {target ? <div role="alertdialog" aria-label="Подтвердите удаление">
        <p>{target.all ? "Удалить все заметки, задачи, историю чата и ожидающие подтверждения?" :
          `Удалить ${target.taskId ? "задачу" : "заметку со всеми задачами"} «${target.title}»?`} Это нельзя отменить.</p>
        <button disabled={locked} onClick={remove}>Подтвердить удаление</button>
        <button onClick={() => setTarget(null)}>Отмена</button>
      </div> : <>
        <select aria-label="Что удалить" value={taskId} disabled={!selected || locked} onChange={e => setTaskId(e.target.value)}>
          <option value="">{selected ? `Заметка: ${selected.title}` : "Нет заметок"}</option>
          {tasks.map(t => <option key={t.id} value={t.id}>Задача: {t.text}</option>)}
        </select>
        <button disabled={locked || !selected || (!!taskId && !task)} onClick={() => selected && setTarget({all: false, page: selected, taskId: task?.id, title: task?.text ?? selected.title})}>Удалить выбранное</button>
        <button disabled={locked} onClick={() => setTarget({all: true})}>Удалить всё</button>
      </>}
    </section>
  </>;
}
