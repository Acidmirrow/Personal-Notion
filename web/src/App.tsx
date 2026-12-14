import { useEffect, useMemo, useState } from "react";
import {
  InboxPage,
  createInboxClient,
} from "@ai-inbox/shared";

const apiBase =
  (import.meta.env.VITE_API_BASE_URL as string | undefined) ??
  (import.meta.env.DEV ? "http://localhost:8031" : "");
const api = createInboxClient({ baseUrl: apiBase });

export default function App() {
  const [pages, setPages] = useState<InboxPage[]>([]);
  const [selected, setSelected] = useState<InboxPage | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [mode, setMode] = useState("connecting");

  useEffect(() => {
    api
      .health()
      .then((health) => setMode(`AI ${health.ai.mode}`))
      .catch(() => setMode("API offline"));
    api
      .listPages()
      .then((items) => {
        setPages(items);
        setSelected(items[0] ?? null);
      })
      .catch((err: Error) => setError(err.message));
  }, []);

  const tasks = useMemo(
    () => selected?.blocks.filter((block) => block.type === "task") ?? [],
    [selected],
  );

  const submit = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      const page = await api.createPage({ text: text.trim() });
      setPages((current) => [page, ...current]);
      setSelected(page);
      setText("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось создать заметку");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">◈</span>
          <div>
            <strong>Personal Notion</strong>
            <small>AI inbox workspace</small>
          </div>
        </div>
        <div className="status">
          <span className={`dot ${mode.includes("offline") ? "dot-off" : ""}`} />
          {mode}
        </div>
        <div className="sidebar-label">Inbox · {pages.length}</div>
        <nav className="page-list">
          {pages.map((page) => (
            <button
              key={page.id}
              className={`page-item ${selected?.id === page.id ? "active" : ""}`}
              onClick={() => setSelected(page)}
            >
              <span className="page-icon">▤</span>
              <span>
                <strong>{page.title}</strong>
                <small>{page.summary || "Без описания"}</small>
              </span>
            </button>
          ))}
          {!pages.length && <p className="muted">Пока пусто — добавьте первую заметку.</p>}
        </nav>
        <p className="sidebar-note">
          AI разбирает текст в заголовок, summary, теги и задачи. API-ключ остаётся на сервере.
        </p>
      </aside>

      <main className="main">
        <header className="topbar">
          <div>
            <span className="eyebrow">WORKSPACE / INBOX</span>
            <h1>Входящие, которые сами становятся структурой</h1>
          </div>
          <span className="mode-pill">{mode}</span>
        </header>

        <section className="capture">
          <textarea
            value={text}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
                event.preventDefault();
                void submit();
              }
            }}
            placeholder="Вставьте заметку, запись встречи или список задач…"
            rows={5}
          />
          <div className="capture-actions">
            <span className="hint">⌘↵ — отправить в AI Inbox</span>
            <button className="primary" onClick={submit} disabled={busy || !text.trim()}>
              {busy ? "AI разбирает…" : "Разобрать в Inbox"}
            </button>
          </div>
          {error && <p className="error">{error}</p>}
        </section>

        {selected ? (
          <article className="page">
            <div className="page-head">
              <div>
                <span className="eyebrow">PAGE</span>
                <h2>{selected.title}</h2>
              </div>
              <div className="tags">
                {selected.tags.map((tag) => (
                  <span className="tag" key={tag}>
                    {tag}
                  </span>
                ))}
              </div>
            </div>
            <div className="blocks">
              {selected.blocks.map((block) => (
                <div className={`block block-${block.type}`} key={block.id}>
                  {block.type === "heading" && <h3>{block.text}</h3>}
                  {block.type === "paragraph" && <p>{block.text}</p>}
                  {block.type === "task" && (
                    <label className="task">
                      <input type="checkbox" defaultChecked={Boolean(block.checked)} />
                      <span>{block.text}</span>
                    </label>
                  )}
                </div>
              ))}
            </div>
            <footer className="page-footer">
              <span>{tasks.length} задач</span>
              <span>{selected.id}</span>
            </footer>
          </article>
        ) : (
          <section className="empty">
            <div className="empty-mark">◈</div>
            <h2>Начните с входящего</h2>
            <p>Текст превратится в страницу с блоками, тегами и задачами.</p>
          </section>
        )}
      </main>
    </div>
  );
}
