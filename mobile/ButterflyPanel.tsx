import { useState } from "react";
import { Pressable, StyleSheet, Text, TextInput, View } from "react-native";
import { assumptions, impactChanges, initialPlan } from "@ai-inbox/shared";
import type { Forecast, ImpactMap, ImpactPlan, InboxClient, InboxPage } from "@ai-inbox/shared";

type Props = { api: InboxClient; pages: InboxPage[]; refresh: (focus?: string) => Promise<void> };

export function ButterflyPanel({ api, pages, refresh }: Props) {
  const projects = pages.filter(p => p.blocks.some(b => b.type === "task" && !b.checked));
  const [ids, select] = useState(projects.slice(0, 1).map(p => p.id));
  const [event, setEvent] = useState("");
  const [map, setMap] = useState<ImpactMap>();
  const [plan, setPlan] = useState<ImpactPlan>();
  const [preview, setPreview] = useState<Forecast>();
  const [index, setIndex] = useState(0);
  const [review, setReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [start, setStart] = useState("");
  const choice = preview?.scenarios[index];
  const label = (id: string) => map?.nodes.find(n => n.id === id)?.label;
  const reset = () => {
    setMap(undefined); setPlan(undefined); setPreview(undefined); setStart(""); setReview(false); setMessage("");
  };
  const run = async (fn: () => Promise<void>) => {
    if (busy) return;
    setBusy(true); setMessage("");
    try { await fn(); }
    catch (e) { setMessage(e instanceof Error ? e.message : "Не удалось обновить план."); }
    finally { setBusy(false); }
  };
  const change = (patch: Partial<ImpactPlan>) => {
    if (plan) setPlan({...plan, ...patch});
    setPreview(undefined); setReview(false); setMessage("");
  };
  const analyze = (manual: boolean) => run(async () => {
    if (!ids.length || !event.trim()) { setMessage("Выберите проект и опишите событие."); return; }
    const data = await api.analyzeImpact(ids, event, manual);
    setMap(data); setPlan(initialPlan(data));
  });
  const button = (text: string, press: () => void, active = false) =>
    <Pressable disabled={busy} onPress={press} style={[s.button, active && s.active]}><Text style={s.text}>{text}</Text></Pressable>;
  return <View style={s.box}>
    <Text style={s.title}>Эффект бабочки</Text>
    {!map || !plan ? <>
      <Text style={s.text}>Заметки проекта · выберите от 2 до 24 открытых задач</Text>
      {projects.map(p => <View key={p.id}>{button(p.title, () => select(ids.includes(p.id) ? ids.filter(i => i !== p.id) : [...ids,p.id]), ids.includes(p.id))}</View>)}
      <TextInput value={event} onChangeText={setEvent} multiline maxLength={600} editable={!busy} style={s.entry} placeholderTextColor="#bbb1a2" placeholder="Что изменилось?"/>
      <Text style={s.text}>AI получит событие и фрагменты выбранных записей.</Text>
      {button("Построить карту", () => void analyze(false), true)}{button("Без модели", () => void analyze(true))}
    </> : review && choice && preview ? <>
      <Text style={s.title}>{choice.title} · {choice.release_due}</Text>
      <Text style={s.text}>{assumptions[choice.key]} Сохраним связи затронутых задач по этому сценарию.</Text>
      {impactChanges(map, plan, choice).map((text,i) => <Text style={s.text} key={i}>{text}</Text>)}
      {button("Подтвердить план", () => void run(async () => {
        const result = await api.applyImpact(plan,choice,preview.expires);
        reset(); setEvent(""); setMessage("План применён");
        try { await refresh(result.page.id); } catch { setMessage("План сохранён. Обновите список."); }
      }),true)}{button("Отмена", () => setReview(false))}
    </> : <>
      <Text style={s.text}>{plan.event} · {map.mode === "live" ? "AI" : "Без LLM"}</Text>
      {button("Изменить событие", reset)}
      {(["delay", "bridge"] as const).map(key => <View key={key} style={s.row}>
        <Text style={s.text}>{key === "delay" ? "Задержка" : "На замену"}, дн.</Text>
        <TextInput editable={!busy} style={s.entry} keyboardType="number-pad" value={String(plan[key])} onChangeText={v => change({[key]:Number(v)})}/>
      </View>)}
      {map.nodes.map(n => <View key={n.id} style={s.node}>
        <Text style={s.title}>{n.label} · {pages.find(p => p.id === n.page)?.title}</Text>
        {choice && n.id in choice.delta && <Text style={s.text}>+{choice.delta[n.id]} дн. → {choice.changes.find(c => c.id === n.id)?.after || plan.dates[n.id]}</Text>}
        <TextInput style={s.entry} editable={!busy} value={plan.dates[n.id]} placeholder="ГГГГ-ММ-ДД" placeholderTextColor="#aaa" onChangeText={v => change({dates:{...plan.dates,[n.id]:v}})}/>
        <View style={s.row}>
          {button("Причина", () => change({source:n.id}), plan.source === n.id)}
          {button("Релиз", () => change({release:n.id}), plan.release === n.id)}
          {button(start ? "Сюда" : "Связать", () => {
            if (start && start !== n.id && !plan.links.some(([a,b]) => a===start && b===n.id)) change({links:[...plan.links,[start,n.id]]});
            setStart(start ? "" : n.id);
          },start === n.id)}
        </View>
      </View>)}
      <Text style={s.text}>Связи · нажмите для исключения</Text>
      {plan.links.map(([a,b],i) => <View key={`${a}-${b}`}>
        {button(`${label(a)} → ${label(b)}`, () => change({links:plan.links.filter((_,j) => i!==j)}))}
        <Text style={s.text}>{(() => {
          const edge = map.edges.find(e => e.start === a && e.end === b);
          if (!edge) return "Вручную";
          return `${edge.kind === "ai" ? "Гипотеза AI · " : ""}${pages.find(p => p.id === edge.page)?.title}: ${edge.quote}`;
        })()}</Text>
      </View>)}
      {button("Рассчитать последствия", () => void run(async () => { setPreview(await api.previewImpact(plan)); setIndex(0); }), true)}
      {preview?.scenarios.map((v,i) => <View key={v.key}>{button(`${v.title} · ${v.release_due}`, () => setIndex(i), index === i)}</View>)}
      {choice && <><Text style={s.text}>{assumptions[choice.key]} {map.advice[choice.key]}</Text>{button("Проверить изменения", () => setReview(true),true)}</>}
    </>}
    {(busy || message) && <Text style={s.title}>{busy ? "Обработка…" : message}</Text>}
  </View>;
}

const s = StyleSheet.create({
  box:{gap:10,marginVertical:16}, title:{fontSize:15,fontWeight:"600",color:"#f5af67"},
  text:{fontSize:13,color:"#eee8df"}, entry:{color:"#eee8df",backgroundColor:"#111",padding:10,borderRadius:8,minWidth:74},
  row:{flexDirection:"row",gap:5,alignItems:"center",flexWrap:"wrap"}, node:{gap:8,padding:10,backgroundColor:"#25211d",borderRadius:10},
  button:{padding:10,borderColor:"#544c44",borderWidth:1,borderRadius:8},active:{borderColor:"#f5af67",backgroundColor:"#503422"},
});
