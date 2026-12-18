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

export default function MobileApp() {
  const [token, setToken] = useState(() => localStorage.getItem(TOKEN_KEY) ?? "");
  const [checking, setChecking] = useState(true);
  const [loginName, setLoginName] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [loginBusy, setLoginBusy] = useState(false);
  const [loginError, setLoginError] = useState("");

  const [pages, setPages] = useState<InboxPage[]>([]);
  const [selected, setSelected] = useState<InboxPage | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [mode, setMode] = useState("connect");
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
        return api.listPages();
      })
      .then((items) => {
        if (!alive || !items) return;
        setPages(items);
        setSelected(items[0] ?? null);
      })
      .catch(() => {
        if (!alive) return;
        localStorage.removeItem(TOKEN_KEY);
        setToken("");
      })
      .finally(() => {
        if (alive) setChecking(false);
      });
    return () => {
      alive = false;
    };
  }, [api, token]);

  const login = async () => {
    if (!loginName.trim() || !loginPassword || loginBusy) return;
    setLoginBusy(true);
    setLoginError("");
    try {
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
      // ignore network error
    }
    localStorage.removeItem(TOKEN_KEY);
    setToken("");
    setPages([]);
    setSelected(null);
    setText("");
    setTab("capture");
  };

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
      <div className="m-auth">
        <div className="m-brand">
          <span>◈</span>
          <div>
            <strong>Personal Notion</strong>
            <small>mobile front</small>
          </div>
        </div>
        <h1>Вход с телефона</h1>
        <p className="m-muted">Тот же backend и тот же аккаунт. Регистрации нет.</p>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void login();
          }}
        >
          <label>
            Логин
            <input
              value={loginName}
              onChange={(event) => setLoginName(event.target.value)}
              autoComplete="username"
              autoCapitalize="none"
            />
          </label>
          <label>
            Пароль
            <input
              type="password"
              value={loginPassword}
              onChange={(event) => setLoginPassword(event.target.value)}
              autoComplete="current-password"
            />
          </label>
          {loginError && <p className="m-error">{loginError}</p>}
          <button className="m-primary" type="submit" disabled={loginBusy}>
            {loginBusy ? "Проверяю…" : "Войти"}
          </button>
        </form>
        <p className="m-foot">API: /api/auth · /api/chat · {AI_MODEL}</p>
      </div>
    );
  }

  const workspaceProps = {
    mobile: true,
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
    <div className="m-app">
      <header className="m-head">
        <div className="m-brand">
          <span>◈</span>
          <div>
            <strong>Personal Notion</strong>
            <small>mobile front</small>
          </div>
        </div>
        <button className="m-logout" onClick={() => void logout()}>
          Выйти
        </button>
      </header>
      <div className="m-status">
        <span className="m-dot" /> {mode} · {AI_MODEL}
      </div>

      <div className="m-tabs" role="tablist" aria-label="Разделы Personal Notion">
        <button
          className={`m-tab ${tab === "capture" ? "active" : ""}`}
          role="tab"
          aria-selected={tab === "capture"}
          onClick={() => setTab("capture")}
        >
          Внести
        </button>
        <button
          className={`m-tab ${tab === "notes" ? "active" : ""}`}
          role="tab"
          aria-selected={tab === "notes"}
          onClick={() => setTab("notes")}
        >
          Заметки
        </button>
        <button
          className={`m-tab ${tab === "links" ? "active" : ""}`}
          role="tab"
          aria-selected={tab === "links"}
          onClick={() => setTab("links")}
        >
          Связи
        </button>
        <button
          className={`m-tab ${tab === "assistant" ? "active" : ""}`}
          role="tab"
          aria-selected={tab === "assistant"}
          onClick={() => setTab("assistant")}
        >
          Помощник
        </button>
        <button
          className={`m-tab quiet ${tab === "monitoring" ? "active" : ""}`}
          role="tab"
          aria-selected={tab === "monitoring"}
          onClick={() => setTab("monitoring")}
        >
          Мониторинг
        </button>
      </div>

      {tab === "capture" && (
        <section className="m-card">
          <label className="m-label">Новая запись в inbox</label>
          <textarea
            value={text}
            onChange={(event) => setText(event.target.value)}
            placeholder="Заметка, встреча или задачи… Несколько заметок разделяйте строкой ---"
            rows={5}
          />
          <button className="m-primary" onClick={() => void submit()} disabled={busy || !text.trim()}>
            {busy ? "AI разбирает…" : "Разобрать в Inbox"}
          </button>
          {error && <p className="m-error">{error}</p>}
        </section>
      )}

      {tab === "notes" && (
        <>
          <section>
            <div className="m-section-head">
              <label className="m-label">INBOX · {pages.length}</label>
              {checking && <span className="m-muted">загрузка…</span>}
            </div>
            <div className="m-pages">
              {pages.map((page) => (
                <button
                  key={page.id}
                  className={`m-page-item ${selected?.id === page.id ? "active" : ""}`}
                  onClick={() => setSelected(page)}
                >
                  <strong>{page.title}</strong>
                  <small>{page.summary || "Без описания"}</small>
                </button>
              ))}
              {!pages.length && !checking && <p className="m-muted">Пока пусто.</p>}
            </div>
          </section>

          {selected && (
            <article className="m-card m-detail">
              <div className="m-tags">
                {selected.tags.map((tag) => (
                  <span key={tag}>{tag}</span>
                ))}
              </div>
              <h2>{selected.title}</h2>
              {selected.blocks.map((block) => (
                <div key={block.id} className="m-block">
                  {block.type === "heading" && <h3>{block.text}</h3>}
                  {block.type === "paragraph" && <p>{block.text}</p>}
                  {block.type === "task" && <div className="m-task">{block.checked ? "☑" : "☐"} {block.text}</div>}
                </div>
              ))}
              <div className="m-page-foot">
                {selected.blocks.filter((block) => block.type === "task").length} задач · общий backend
              </div>
            </article>
          )}

          <Workspace active="notes" {...workspaceProps} />
        </>
      )}

      {tab === "links" && <Butterfly pages={pages} {...workspaceProps} onOpen={page => {
              setSelected(page);
              setTab("notes");
            }} />}
      {tab === "assistant" && <Workspace active="assistant" {...workspaceProps} />}

      {tab === "monitoring" && <Workspace active="monitoring" {...workspaceProps} />}
    </div>
  );
}
