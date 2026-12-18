import { useState } from "react";
import { assumptions, impactChanges, initialPlan } from "@ai-inbox/shared";
import type { Forecast, ImpactMap, ImpactPlan, InboxClient, InboxPage } from "@ai-inbox/shared";
import { day, ImpactGraph } from "./ImpactGraph";
import "./butterfly.css";

type Props = {
  api: InboxClient; selected: InboxPage | null; pages: InboxPage[];
  onOpen: (page: InboxPage) => void;
  onPages: (pages: InboxPage[], focus?: string) => void;
};

const openCount = (page: InboxPage) => page.blocks.filter(b => b.type === "task" && !b.checked).length;

export function Butterfly({api, selected, pages, onPages, onOpen}: Props) {
  const first = selected && openCount(selected) ? selected : pages.find(openCount);
  const [ids, setIds] = useState(first ? [first.id] : []);
  const [event, setEvent] = useState("");
  const [map, setMap] = useState<ImpactMap>();
  const [plan, setPlan] = useState<ImpactPlan>();
  const [forecast, setForecast] = useState<Forecast>();
  const [index, setIndex] = useState(0);
  const [review, setReview] = useState(false);
  const [saved, setSaved] = useState<{project: string; receipt: string}>();
  const done = !!saved;
  const taskCount = pages.filter(p => ids.includes(p.id)).reduce((count, p) => count + openCount(p), 0);
  const ready = taskCount >= 2 && taskCount <= 24 && !!event.trim();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const choice = forecast?.scenarios[index];
  const title = (id: string) => pages.find(p => p.id === id)?.title ?? "Заметка";
  const label = (id: string) => map?.nodes.find(n => n.id === id)?.label;
  const options = map?.nodes.map(n => <option value={n.id} key={n.id}>{n.label} · {title(n.page)}</option>);
  const reset = () => {
    setMap(undefined); setPlan(undefined); setForecast(undefined); setIndex(0);
    setReview(false); setSaved(undefined); setError(""); setStart(""); setEnd("");
  };
  const change = (patch: Partial<ImpactPlan>) => {
    if (!plan) return;
    setPlan({...plan, ...patch}); setReview(false); setForecast(undefined); setError("");
  };
  const run = async (message: string, operation: () => Promise<void>) => {
    if (busy) return;
    setBusy(message); setError("");
    try { await operation(); }
    catch (e) { setError(e instanceof Error ? e.message : "Проверьте соединение и повторите попытку."); }
    finally { setBusy(""); }
  };
  const analyze = (manual: boolean) => run("Проверяю источники и связи…", async () => {
    const data = await api.analyzeImpact(ids, event.trim(), manual);
    setMap(data); setPlan(initialPlan(data));
  });
  const calculate = () => plan && run("Сравниваю варианты…", async () => {
    setForecast(await api.previewImpact(plan)); setIndex(0);
  });
  const apply = () => plan && choice && forecast && review && !done && run("Сохраняю план…", async () => {
    const result = await api.applyImpact(plan, choice, forecast.expires);
    setReview(false); setSaved({project: result.page.id, receipt: result.receipt});
    try { onPages(await api.listPages(), result.page.id); }
    catch { setError("План сохранён. Обновите список заметок."); }
  });
  const openNote = (id: string) => run("Открываю заметку…", async () => {
    onOpen(await api.getPage(id));
  });
  const savedDays = plan && choice ? plan.delay - choice.delta[plan.release] : 0;
  const comparison = savedDays > 0 ? `На ${savedDays} дн. раньше полного переноса.` : "";
  const addEdge = () => {
    if (plan && start && end && start !== end && !plan.links.some(([a,b]) => a === start && b === end)) {
      change({links: [...plan.links, [start,end]]}); setStart(end); setEnd("");
    }
  };

  return <section className="bf" aria-label="Эффект бабочки">
    <fieldset disabled={!!busy}>
      <div className="bf-bar">
        <svg width="31" height="26" viewBox="0 0 32 26" aria-hidden="true"><path fill="currentColor" d="M15 13Q-4-10 2 10Q3 14 9 14Q0 23 10 24Q15 23 15 13M17 13Q36-10 30 10Q29 14 23 14Q32 23 22 24Q17 23 17 13"/></svg>
        <strong>{map ? plan?.event || "Карта зависимостей" : "Одно изменение. Какие сроки под угрозой?"}</strong>
        {map && !review && <button className="bf-plain" onClick={async () => {
          reset(); if (done) setEvent("");
          await run("Обновляю список…", async () => onPages(await api.listPages()));
        }}>{done ? "Новый расчёт" : "Изменить событие"}</button>}
      </div>
      {!map && <div className="bf-setup">
        <div>
          <label>Что изменилось?
            <textarea rows={3} maxLength={600} value={event} onChange={e => setEvent(e.target.value)}
              placeholder="Например: поставка API задерживается на 10 дней" />
          </label>
          <label>Или взять событие из заметки
            <select value="" onChange={e => {
              const p = pages.find(item => item.id === e.target.value);
              if (p) setEvent([p.title,p.summary].filter(Boolean).join(". ").slice(0,600));
            }}><option value="">Выберите заметку…</option>{pages.map(p => <option key={p.id} value={p.id}>{p.title}</option>)}</select>
          </label>
          <div className="bf-controls">
            <button className="bf-primary" disabled={!ready} onClick={() => analyze(false)}>Построить карту</button>
            <button className="bf-plain" disabled={!ready} onClick={() => analyze(true)}>Без модели</button>
          </div>
          <p>Открытых задач в выборке: {taskCount}. Нужно от 2 до 24. Для разбора AI получит событие и фрагменты выбранных записей.</p>
        </div>
        <div><strong>Заметки проекта · {ids.length} из 12</strong>
          <div className="bf-picker">{pages.filter(openCount).map(p => <label key={p.id}>
            <input type="checkbox" checked={ids.includes(p.id)} disabled={!ids.includes(p.id) && ids.length >= 12}
              onChange={() => setIds(ids.includes(p.id) ? ids.filter(i => i !== p.id) : [...ids,p.id])}/>
            <span>{p.title}</span><b>{openCount(p)}</b></label>)}
            {!first && <p>Во вкладке «Внести» добавьте заметку с задачами. Завершённые задачи не участвуют.</p>}
          </div>
          <p>Даты можно задать при расчёте или в конце задачи: «Релиз · 2027-01-12». Явные связи в тексте: «API → Проверка → Релиз».</p>
        </div>
      </div>}
      {map && plan && <>
        <ImpactGraph map={map} plan={plan} forecast={forecast} choice={choice} applied={done}/>
        {saved && choice ? <div className="bf-success" role="status">
          <strong>План применён · {choice.title}</strong>
          <p>Релиз: {day(plan.dates[plan.release])} → {day(choice.release_due)}. {comparison}</p>
          <div className="bf-controls">
            <button className="bf-primary" onClick={() => openNote(saved.project)}>Открыть задачи</button>
            <button className="bf-plain" onClick={() => openNote(saved.receipt)}>Открыть решение</button>
          </div>
        </div> : <>
          {!review && <>
            <div className="bf-inputs">
              <label>Что задержалось?<select value={plan.source} onChange={e => change({source:e.target.value})}><option value="">Уточните задачу</option>{options}</select></label>
              <label>Цель / релиз<select value={plan.release} onChange={e => change({release:e.target.value})}><option value="">Выберите цель</option>{options}</select></label>
              <label>Задержка, дн.<input type="number" min="1" max="365" value={plan.delay || ""} onChange={e => change({delay:Number(e.target.value)})}/></label>
              <label>На замену, дн.<input type="number" min="0" max={plan.delay} value={plan.bridge} onChange={e => change({bridge:Number(e.target.value)})}/></label>
            </div>
            <details className="bf-edit" open={!plan.links.length || map.nodes.some(n => !plan.dates[n.id]) || undefined}>
              <summary>Проверить связи, сроки и источники · {map.mode === "live" ? "AI + поиск" : map.mode === "manual" ? "вручную" : "тест без LLM"}</summary>
              <div className="bf-grid">{map.nodes.map(n => <label key={n.id}>{n.label} · {title(n.page)}
                <input type="date" value={plan.dates[n.id]} onChange={e => change({dates:{...plan.dates,[n.id]:e.target.value}})}/></label>)}</div>
              {plan.links.map(([a,b],i) => {
                const e = map.edges.find(edge => edge.start === a && edge.end === b);
                return <div key={`${a}-${b}`} className="bf-link"><div><strong>{label(a)} → {label(b)}</strong>
                  <p>{e ? `${e.kind === "ai" ? "Гипотеза AI · " : ""}${title(e.page)}: ${e.quote}` : "Добавлено вручную"}</p></div>
                  <button className="bf-plain" onClick={() => change({links:plan.links.filter((_,j) => j !== i)})}>Исключить</button></div>;
              })}
              <div className="bf-controls"><select aria-label="Предшественник" value={start} onChange={e => setStart(e.target.value)}><option value="">Сначала…</option>{options}</select>→
                <select aria-label="Зависимая задача" value={end} onChange={e => setEnd(e.target.value)}><option value="">Затем…</option>{options}</select>
                <button className="bf-plain" onClick={addEdge} disabled={!start || !end || start === end || plan.links.some(([a,b]) => a === start && b === end)}>Добавить связь</button></div>
              {map.sources.map((s,i) => <p key={i}><b>{s.title} · {day(s.updated_at.slice(0,10))}</b> — {s.fragment}</p>)}
            </details>
            {!forecast && <div className="bf-controls"><button className="bf-primary" onClick={calculate}
              disabled={!plan.delay || !plan.event || !plan.release || !plan.source || !plan.links.length}>Рассчитать последствия</button>
              <span>{map.edges.some(e => e.kind === "ai") ? "Есть гипотезы AI. Проверьте связи по цитатам." : "Расчёт не изменит заметки."}</span></div>}
          </>}
          {forecast && choice && !review && <>
            <div className="bf-choices">{forecast.scenarios.map((s,i) => <button key={s.key} className="bf-choice" aria-pressed={i===index} onClick={() => setIndex(i)}>
              <span>{["A","B","C"][i]} · {s.title}</span><strong>{day(s.release_due)}</strong>
              <small>{s.delta[plan.release] ? `+${s.delta[plan.release]} дн.` : "В срок"} · новых задач: {s.extra.length}</small>
            </button>)}</div>
            <div className="bf-controls"><div className="bf-explain"><strong>{comparison} {assumptions[choice.key]}</strong>
              {map.advice[choice.key] && <p>Совет AI: {map.advice[choice.key]}</p>}</div>
              <button className="bf-primary" onClick={() => setReview(true)}>Проверить изменения</button></div>
          </>}
          {review && choice && <div className="bf-review"><strong>{choice.title} · {day(choice.release_due)}</strong>
            <p>{assumptions[choice.key]} Сохраним связи затронутых задач с учётом этого варианта.</p>
            <ul>{impactChanges(map,plan,choice).map((text,i) => <li key={i}>{text}</li>)}</ul>
            <div className="bf-controls"><button className="bf-primary" onClick={apply}>Подтвердить план</button>
              <button className="bf-plain" onClick={() => setReview(false)}>Отмена</button></div></div>}
        </>}
      </>}
    </fieldset>
    {busy && <div role="status">{busy}</div>}
    {error && <div role="alert">{error}</div>}
  </section>;
}
