import { useEffect, useRef, useState } from "react";
import {
  AI_MODEL,
  ApiError,
  ChatMessage,
  InboxClient,
  InboxPage,
  LimitsStatus,
  MeasurementReport,
  MonitoringAlert,
  MonitoringReport,
  MonitoringStatus,
  MonitoringSummary,
} from "@ai-inbox/shared";
import "./workspace.css";

const labels: Record<string, string> = {
  search_pages: "Поиск", filter_pages: "Фильтр", get_page: "Чтение заметки",
  count_tasks: "Подсчёт задач", rag_search: "Поиск по тексту", create_page: "Новая заметка",
  create_pages: "Новые заметки", update_page: "Правка заметки", add_task: "Новая задача",
  add_tasks: "Новые задачи", update_task: "Правка задачи",
  monitoring_summary: "Сводка мониторинга", monitoring_requests: "Запросы мониторинга",
  monitoring_errors: "Ошибки мониторинга", monitoring_alerts: "Тревоги мониторинга",
};

type WorkspaceTab = "notes" | "assistant" | "monitoring";

type Props = {
  api: InboxClient;
  mobile?: boolean;
  active?: WorkspaceTab;
  selected: InboxPage | null;
  busy: boolean;
  onPages: (items: InboxPage[], focus?: string) => void;
  onReset: () => void;
};

type Target = { all: true } | { all: false; page: InboxPage; taskId?: string; title: string };

export function Workspace({ api, mobile, active = "assistant", selected, busy, onPages, onReset }: Props) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [reviewId, setReviewId] = useState<string>();
  const [input, setInput] = useState("");
  const [working, setWorking] = useState("");
  const [error, setError] = useState("");
  const [taskId, setTaskId] = useState("");
  const [target, setTarget] = useState<Target | null>(null);
  const [monitor, setMonitor] = useState<MonitoringSummary | null>(null);
  const [monitorStatus, setMonitorStatus] = useState<MonitoringStatus | null>(null);
  const [monitorReports, setMonitorReports] = useState<MonitoringReport[]>([]);
  const [monitorAlerts, setMonitorAlerts] = useState<MonitoringAlert[]>([]);
  const [monitorError, setMonitorError] = useState("");
  const [monitorBusy, setMonitorBusy] = useState(false);
  const [limits, setLimits] = useState<LimitsStatus | null>(null);
  const [monitorReload, setMonitorReload] = useState(0);
  const [measurement, setMeasurement] = useState<MeasurementReport | null>(null);
  const [measureBusy, setMeasureBusy] = useState(false);
  const [measureError, setMeasureError] = useState("");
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
    if (locked || active === "monitoring") return;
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
  }, [api, locked, active]);

  useEffect(() => {
    if (locked || active !== "monitoring") return;
    let stopped = false;
    let timer: number | undefined;
    const refresh = async () => {
      try {
        const [summary, status, reports, alerts, limitState] = await Promise.all([
          api.monitoringSummary("24h"),
          api.monitoringStatus(),
          api.monitoringReports(3),
          api.monitoringAlerts(5),
          api.limitsStatus(),
        ]);
        if (stopped) return;
        setMonitor(summary);
        setMonitorStatus(status);
        setMonitorReports(reports);
        setMonitorAlerts(alerts);
        setLimits(limitState);
        setMonitorError("");
      } catch {
        if (!stopped) setMonitorError("Мониторинг пока недоступен.");
      } finally {
        if (!stopped) timer = window.setTimeout(refresh, 10000);
      }
    };
    void refresh();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [api, locked, monitorReload, active]);

  const runMeasurements = async () => {
    if (measureBusy) return;
    setMeasureBusy(true);
    setMeasureError("");
    try {
      const report = await api.monitoringMeasure();
      setMeasurement(report);
      setMonitorReload((value) => value + 1);
    } catch (e) {
      setMeasureError(e instanceof ApiError ? e.message : "Не удалось выполнить замеры.");
    } finally {
      setMeasureBusy(false);
    }
  };

  const generateMonitoringReport = async () => {
    if (monitorBusy) return;
    setMonitorBusy(true);
    setMonitorError("");
    try {
      await api.generateMonitoringReport();
      setMonitorReload((value) => value + 1);
    } catch (e) {
      setMonitorError(e instanceof ApiError ? e.message : "Не удалось сформировать сводку.");
    } finally {
      setMonitorBusy(false);
    }
  };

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
    {active === "assistant" && <section className={mobile ? "m-card" : "ai-chat"}>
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
    </section>}
    {active === "notes" && <section className="manual-delete" aria-label="Ручное удаление">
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
    </section>}
    {active === "monitoring" && <section className={mobile ? "m-card monitoring-panel" : "monitoring-panel"} aria-label="Мониторинг сервиса">
      <div className={mobile ? "m-section-head" : "ai-head"}>
        <strong>Мониторинг · Prometheus</strong>
        <span className={mobile ? "m-chip" : "model-pill"}>
          {monitorStatus?.watcher.enabled ? "наблюдатель активен" : "наблюдатель выключен"}
        </span>
      </div>
      {monitor && (
        <div className="monitor-grid">
          <div><span>Запросов</span><b>{monitor.requests}</b></div>
          <div><span>Ошибки</span><b>{monitor.errors} · {(monitor.error_rate * 100).toFixed(1)}%</b></div>
          <div><span>Расход</span><b>${monitor.cost_usd.toFixed(4)}</b></div>
          <div><span>Токены</span><b>{monitor.total_tokens}</b></div>
          <div><span>Среднее</span><b>{monitor.avg_duration_ms} мс</b></div>
          <div><span>p95</span><b>{monitor.p95_duration_ms} мс</b></div>
        </div>
      )}
      {limits && (
        <p className="monitor-tools">
          Лимит: {limits.user_requests_today}/{limits.user_daily_limit} запросов · бюджет ${limits.daily_cost_usd.toFixed(4)} / ${limits.daily_budget_usd.toFixed(2)}
          {limits.limited_requests_today ? ` · отказов по лимиту: ${limits.limited_requests_today}` : ""}
        </p>
      )}
      {monitor && (monitor.cache.hits > 0 || monitor.avg_queue_ms > 0) && (
        <p className="monitor-tools">
          Кэш: {monitor.cache.hits} попаданий · сохранено ${monitor.cache.saved_cost_usd.toFixed(4)} · очередь: среднее {monitor.avg_queue_ms} мс
        </p>
      )}
      {!!monitor?.tools.length && (
        <p className="monitor-tools">
          Инструменты: {monitor.tools.map((item) => `${item.tool} ×${item.count}`).join(", ")}
        </p>
      )}
      {!!monitor?.top_expensive.length && (
        <details className="monitor-details">
          <summary>Самые дорогие и медленные запросы</summary>
          <ul>
            {monitor.top_expensive.map((request) => (
              <li key={request.id}>
                {request.kind} · ${request.cost_usd.toFixed(4)} · {request.total_tokens} ток. · {request.duration_ms} мс
              </li>
            ))}
          </ul>
        </details>
      )}
      {!!monitorAlerts.length && (
        <div className="monitor-alerts">
          <strong>Тревоги</strong>
          {monitorAlerts.slice(0, 3).map((alert) => (
            <p key={alert.id}>{alert.created_at} · {alert.message}</p>
          ))}
        </div>
      )}
      {monitorReports[0] && (
        <pre className="monitor-report">{monitorReports[0].text}</pre>
      )}
      {measurement && (
        <div className="monitor-measure">
          <strong>Замеры · {measurement.period}</strong>
          <p>
            Сейчас: {measurement.current.requests} запросов · ошибок {measurement.current.errors} · расход ${measurement.current.cost_usd.toFixed(4)} ·
            $/запрос ${measurement.comparison.cost_per_request_after.toFixed(6)}
            {measurement.comparison.delta_pct !== null ? ` (${measurement.comparison.delta_pct > 0 ? "+" : ""}${measurement.comparison.delta_pct}% к базе Дня 33)` : ""}
          </p>
          <p>
            База Дня 33: {measurement.baseline_day33.requests} запросов · ${measurement.baseline_day33.cost_usd.toFixed(4)} ·
            $/запрос ${measurement.comparison.cost_per_request_before.toFixed(6)}
          </p>
          <p>
            Кэш: {measurement.checks.cache.hits} попаданий · экономия ${measurement.checks.cache.saved_cost_usd.toFixed(4)} ·
            очередь: avg {measurement.checks.reliability.avg_queue_ms} / max {measurement.checks.reliability.max_queue_ms} мс ·
            cheap-модель: {measurement.checks.cheap_model.requests} запросов ({measurement.checks.cheap_model.model})
          </p>
          <p>
            Лимит: {measurement.limits.user_requests_today}/{measurement.limits.user_daily_limit} ·
            бюджет: ${measurement.limits.daily_cost_usd.toFixed(4)} / ${measurement.limits.daily_budget_usd.toFixed(2)}
          </p>
          <p className="monitor-muted">{measurement.comparison.note}</p>
        </div>
      )}
      <div className="monitor-actions">
        <button disabled={locked || monitorBusy} onClick={() => void generateMonitoringReport()}>
          {monitorBusy ? "Собираю сводку…" : "Сформировать сводку"}
        </button>
        <button disabled={locked || measureBusy} onClick={() => void runMeasurements()}>
          {measureBusy ? "Измеряю…" : "Замерить"}
        </button>
        {monitorStatus && (
          <span className="monitor-muted">
            отчёт каждые {Math.round(monitorStatus.watcher.report_interval_s / 3600)} ч · бюджет ${monitorStatus.watcher.budget_usd}
            {monitorStatus.watcher.webhook_configured ? " · webhook настроен" : " · канал: приложение"}
          </span>
        )}
      </div>
      {measureError && <p className={mobile ? "m-error" : "error"} role="alert">{measureError}</p>}
      {monitorError && <p className={mobile ? "m-error" : "error"} role="alert">{monitorError}</p>}
    </section>}
  </>;
}
