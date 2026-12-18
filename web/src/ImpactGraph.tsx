import { useState } from "react";
import type { CSSProperties } from "react";
import type { ImpactMap, ImpactPlan, ImpactChoice, Forecast } from "@ai-inbox/shared";

export const day = (s?: string) => s ? s.split("-").reverse().join(".") : "Нет даты";

// Слои от предшественников к зависимым задачам. Цикл можно увидеть и убрать до расчёта.
function layout(map: ImpactMap, plan: ImpactPlan) {
  const levels = new Map<string, number>();
  const pending = new Set(map.nodes.map(n => n.id));
  while (pending.size) {
    const ready = [...pending].filter(id => !plan.links.some(([a,b]) => b === id && pending.has(a)));
    if (!ready.length) break;
    ready.forEach(id => {
      levels.set(id, 1 + Math.max(-1, ...plan.links.filter(([,b]) => b === id).map(([a]) => levels.get(a)!)));
      pending.delete(id);
    });
  }
  const last = 1 + Math.max(-1, ...levels.values());
  const columns = Array.from({length: last + (pending.size ? 1 : 0)}, (_, i) =>
    map.nodes.filter(n => (levels.get(n.id) ?? last) === i));
  const width = columns.length * 183 - 24;
  const height = Math.max(208, ...columns.map(col => col.length * 100));
  const positions = new Map<string, {x: number; y: number}>();
  columns.forEach((col, i) => col.forEach((n,j) => positions.set(n.id, {
    x: i * 183 + 8, y: (height - col.length * 100) / 2 + j * 100 + 11,
  })));
  return { width, height, positions, cycle: pending.size > 0 };
}

export function ImpactGraph({map, plan, forecast, choice, applied}: {
  map: ImpactMap; plan: ImpactPlan; forecast?: Forecast; choice?: ImpactChoice; applied: boolean;
}) {
  const [picked, pick] = useState("");
  const {width, height, positions, cycle} = layout(map, plan);
  const detail = map.nodes.find(n => n.id === picked);
  const label = (id: string) => map.nodes.find(n => n.id === id)?.label;
  const tone = (id: string) => {
    if (!choice || choice.delta[id] === undefined) return "neutral";
    if (applied || !choice.delta[id]) return "safe";
    return choice.delta[id] < plan.delay ? "soft" : "risk";
  };
  const stats = forecast && Object.keys(forecast.depth).length - 1;
  return <section className="bf-chart" aria-label="Карта зависимостей">
    <header><span>{forecast ? `Зависимых задач: ${stats}` : `Открытых задач: ${map.nodes.length}`}</span>
      <span>{cycle ? "Проверьте цикл" : `Связей: ${plan.links.length}`}</span>
      <span className="bf-date">{plan.release && `Релиз · ${day(choice?.release_due || plan.dates[plan.release])}`}</span>
    </header>
    <div className="bf-scroll" tabIndex={0}>
      <div className="bf-plane" style={{width, height}} key={`${choice?.key}-${applied}`}>
        <svg width={width} height={height} aria-hidden="true">
          {plan.links.map(([a,b]) => {
            const start = positions.get(a)!, end = positions.get(b)!;
            const x = start.x + 143, y = start.y + 39, tx = end.x, ty = end.y + 39;
            const changed = choice && ((choice.key === "bridge" && a === plan.source) ||
              (choice.key === "mvp" && b === plan.release && a in choice.delta));
            return <g key={`${a}-${b}`} className={`bf-${tone(b)} ${changed ? "bf-bypass" : ""}`}>
              <path d={`M${x} ${y} C${x+24} ${y},${tx-24} ${ty},${tx} ${ty}`} />
              <path d={`M${tx-6} ${ty-4} l5 4 -5 4`} />
            </g>;
          })}
        </svg>
        {map.nodes.map(n => {
          const {x,y} = positions.get(n.id)!;
          const delta = choice?.delta[n.id];
          const after = choice?.changes.find(c => c.id === n.id)?.after;
          return <button type="button" className={`bf-node bf-${tone(n.id)}`} key={n.id}
            title={n.label} aria-pressed={picked === n.id} onClick={() => pick(picked === n.id ? "" : n.id)}
            style={{left:x, top:y, "--lag": `${(forecast?.depth[n.id] ?? 0)*190}ms`} as CSSProperties}>
            <small>{n.id === plan.source ? "◉ Причина" : n.id === plan.release ? "◆ Релиз" : "Задача"}
              {delta !== undefined && <b>{delta ? `+${delta} дн.` : "в срок"}</b>}</small>
            <strong>{n.label}</strong><span>{day(after || plan.dates[n.id])}</span>
          </button>;
        })}
      </div>
    </div>
    <footer>{detail ? <><b>{detail.label}</b> · {day(plan.dates[picked])} · Исходные связи: {plan.links.filter(([,b]) => b === picked).map(([a]) => label(a)).join(", ") || "нет"}</> :
      applied ? "План сохранён. Зелёный цвет означает принятые сроки, а не завершение работ." :
      choice?.key === "bridge" ? "Пунктир — временная замена. Янтарный — сокращённая задержка." :
      choice?.key === "mvp" ? "Пунктир — исключено из первого выпуска. Зелёный — остаётся в срок." :
      "Нажмите на задачу, чтобы увидеть её связи. Стрелка ведёт к зависимой задаче."}</footer>
  </section>;
}
