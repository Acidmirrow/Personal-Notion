import { Workspace } from "./Workspace";
import { Butterfly } from "./Butterfly";
import { useEffect, useMemo, useState } from "react";
import {
  AI_MODEL,
  InboxPage,
  createInboxClient,
} from "@ai-inbox/shared";

const apiBase =
  (import.meta.env.VITE_API_BASE_URL as string | undefined) ??
  (import.meta.env.DEV ? "http://localhost:8031" : "");
const TOKEN_KEY = "pn_access_token";

type Tab = "capture" | "notes" | "links" | "assistant" | "monitoring";

const TAB_TITLES: Record<Tab, string> = {
  capture: "Внести заметки и задачи",
  notes: "Заметки",
  links: "Эффект бабочки",
  assistant: "Помощник",
  monitoring: "Мониторинг",
};

export default function App() {
  const [token, setToken] = useState(() => localStorage.getItem(TOKEN_KEY) ?? "");
  const [checking, setChecking] = useState(true);
  const [pages, setPages] = useState<InboxPage[]>([]);
  const [selected, setSelected] = useState<InboxPage | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [mode, setMode] = useState("connecting");

  const [loginName, setLoginName] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [loginBusy, setLoginBusy] = useState(false);
  const [loginError, setLoginError] = useState("");

  const [view, setView] = useState<"web" | "mobile">("web");
  const [tab, setTab] = useState<Tab>("capture");

  const api = useMemo(() => createInboxClient({ baseUrl: apiBase, token }), [token]);
  const publicApi = useMemo(() => createInboxClient({ baseUrl: apiBase }), []);

  useEffect(() => {
    publicApi
      .health()
      .then((health) => setMode(health.ai.mode === "mock" ? "Тестовый режим · без LLM" : "AI · онлайн"))
      .catch(() => setMode("API offline"));
  }, [publicApi]);

  useEffect(() => {
    if (!token) {
      setChecking(false);
      return;
    }
    let alive = true;
    api
      .me()
      .then((auth) => {
        if (!alive) return;
        if (!auth.authenticated) throw new Error("Требуется авторизация");
        return api.listPages().then((items) => {
          if (!alive) return;
          setPages(items);
          setSelected(items[0] ?? null);
        });
      })
      .catch(() => {
        if (!alive) return;
        localStorage.removeItem(TOKEN_KEY);
        setToken("");
        setPages([]);
        setSelected(null);
      })
      .finally(() => {
        if (alive) setChecking(false);
      });
    return () => {
      alive = false;
    };
  }, [api, publicApi, token]);

  const login = async () => {
    if (!loginName.trim() || !loginPassword || loginBusy) return;
    setLoginBusy(true);
    setLoginError("");
    try {
      // me() проверяет cookie, но новый токен сохраняем для Authorization.
      const session = await publicApi.login({
        username: loginName.trim(),
        password: loginPassword,
      });
      localStorage.setItem(TOKEN_KEY, session.access_token);
      setToken(session.access_token);
      setLoginPassword("");
      setChecking(true);
    } catch (err) {
      setLoginError(err instanceof Error ? err.message : "Не удалось войти");
    } finally {
      setLoginBusy(false);
    }
  };

  const logout = async () => {
    try {
      await api.logout();
    } catch {
      // даже при сетевой ошибке очищаем локальную сессию
    }
    localStorage.removeItem(TOKEN_KEY);
    setToken("");
    setPages([]);
    setSelected(null);
    setText("");
    setTab("capture");
  };

  const tasks = useMemo(
    () => selected?.blocks.filter((block) => block.type === "task") ?? [],
    [selected],
  );

  const submit = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      const notes = text
        .split(/^\s*---\s*$/m)
        .map((item) => item.trim())
        .filter(Boolean);
      if (notes.length > 1) {
        const created = await api.createPages(notes.map((item) => ({ text: item })));
        setPages((current) => [...created, ...current]);
        setSelected(created[0] ?? null);
      } else {
        const page = await api.createPage({ text: notes[0] ?? text.trim() });
        setPages((current) => [page, ...current]);
        setSelected(page);
      }
      setText("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось создать заметку");
    } finally {
      setBusy(false);
    }
  };

  if (!token) {
    return (
      <div className="auth-shell">
        <form
          className="auth-card"
          onSubmit={(event) => {
            event.preventDefault();
            void login();
          }}
        >
          <div className="brand auth-brand">
            <span className="brand-mark">◈</span>
            <div>
              <strong>Personal Notion</strong>
              <small>AI inbox workspace</small>
            </div>
          </div>
          <h1>Вход в рабочее пространство</h1>
          <p className="auth-caption">Доступ только для владельца аккаунта.</p>
          <label className="field">
            <span>Логин</span>
            <input
              value={loginName}
              onChange={(event) => setLoginName(event.target.value)}
              autoComplete="username"
              autoFocus
            />
          </label>
          <label className="field">
            <span>Пароль</span>
            <input
              type="password"
              value={loginPassword}
              onChange={(event) => setLoginPassword(event.target.value)}
              autoComplete="current-password"
            />
          </label>
          {loginError && <p className="error">{loginError}</p>}
          <button className="primary auth-submit" type="submit" disabled={loginBusy}>
            {loginBusy ? "Проверяю…" : "Войти"}
          </button>
          <p className="auth-footer">AI-модель: {AI_MODEL}</p>
        </form>
      </div>
    );
  }

  const workspaceProps = {
    api,
    busy,
    selected,
    onPages: (items: InboxPage[], focus?: string) => {
      setPages(items);
      setSelected((current) => items.find((p) => p.id === (focus ?? current?.id)) ?? items[0] ?? null);
    },
    onReset: () => {
      setText("");
      setSelected(null);
      setPages([]);
    },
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
        <div className="sidebar-spacer" />
        <button className="logout" onClick={() => void logout()}>
          Выйти
        </button>
      </aside>

      <main className="main">
        <header className="topbar">
          <div>
            <span className="eyebrow">PERSONAL NOTION</span>
            <h1>{TAB_TITLES[tab]}</h1>
          </div>
          {tab !== "capture" && (
            <div className="topbar-meta">
              <span className="mode-pill">{mode}</span>
              <span className="model-pill">{AI_MODEL}</span>
            </div>
          )}
        </header>

        <div className="front-tabs" role="tablist" aria-label="Фронты Personal Notion">
          <button
            className={`front-tab ${view === "web" ? "active" : ""}`}
            role="tab"
            aria-selected={view === "web"}
            onClick={() => setView("web")}
          >
            Веб-фронт
          </button>
          <button
            className={`front-tab ${view === "mobile" ? "active" : ""}`}
            role="tab"
            aria-selected={view === "mobile"}
            onClick={() => setView("mobile")}
          >
            Мобильный фронт · эмуляция
          </button>
        </div>

        {view === "mobile" ? (
          <section className="mobile-stage">
            <div className="phone-frame">
              <div className="phone-notch" />
              <iframe title="Personal Notion — мобильный фронт" src="/mobile.html" />
            </div>
            <div className="mobile-note">
              <span className="eyebrow">MOBILE FRONT</span>
              <h2>Отдельный мобильный фронт</h2>
              <p>
                Это отдельная мобильная сборка Personal Notion. Она использует тот же
                backend: авторизацию, страницы и AI-чат. Войдите один раз в веб-фронте —
                сессия общая.
              </p>
              <p className="mobile-note-muted">
                Проверка единого API: /api/auth · /api/pages · /api/chat
              </p>
              <a className="mobile-standalone-link" href="/mobile.html" target="_blank" rel="noreferrer">
                Открыть мобильное приложение отдельно ↗
              </a>
            </div>
          </section>
        ) : (
          <>
            <div className="workspace-tabs" role="tablist" aria-label="Разделы Personal Notion">
              <button
                className={`workspace-tab ${tab === "capture" ? "active" : ""}`}
                role="tab"
                aria-selected={tab === "capture"}
                onClick={() => setTab("capture")}
              >
                Внести
              </button>
              <button
                className={`workspace-tab ${tab === "notes" ? "active" : ""}`}
                role="tab"
                aria-selected={tab === "notes"}
                onClick={() => setTab("notes")}
              >
                Заметки
              </button>
              <button
                className={`workspace-tab ${tab === "links" ? "active" : ""}`}
                role="tab"
                aria-selected={tab === "links"}
                onClick={() => setTab("links")}
              >
                Связи
              </button>
              <button
                className={`workspace-tab ${tab === "assistant" ? "active" : ""}`}
                role="tab"
                aria-selected={tab === "assistant"}
                onClick={() => setTab("assistant")}
              >
                Помощник
              </button>
              <button
                className={`workspace-tab quiet ${tab === "monitoring" ? "active" : ""}`}
                role="tab"
                aria-selected={tab === "monitoring"}
                onClick={() => setTab("monitoring")}
              >
                Мониторинг
              </button>
            </div>

            {tab === "capture" && (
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
                  placeholder="Вставьте заметку, встречу или задачи… Несколько заметок разделяйте строкой ---"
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
            )}

            {tab === "notes" && (
              <section className="notes-layout">
                <aside className="notes-list-panel">
                  <div className="sidebar-label">Inbox · {pages.length}</div>
                  <nav className="page-list" aria-label="Список заметок">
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
                    {!pages.length && !checking && (
                      <p className="muted">Пока пусто — добавьте первую заметку.</p>
                    )}
                  </nav>
                </aside>
                <div className="notes-detail-panel">
                  <Workspace active="notes" {...workspaceProps} />
                  {selected ? (
                    <article className="page notes-page">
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
                                <input type="checkbox" checked={Boolean(block.checked)} readOnly />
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
                </div>
              </section>
            )}

            {tab === "links" && <Butterfly pages={pages} {...workspaceProps} onOpen={page => {
              setSelected(page);
              setTab("notes");
            }} />}
            {tab === "assistant" && <Workspace active="assistant" {...workspaceProps} />}

            {tab === "monitoring" && <Workspace active="monitoring" {...workspaceProps} />}
          </>
        )}
      </main>
    </div>
  );
}
