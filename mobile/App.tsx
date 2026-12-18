import { useEffect, useMemo, useState } from "react";
import { ButterflyPanel } from "./ButterflyPanel";
import {
  ActivityIndicator,
  Alert,
  FlatList,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  SafeAreaView,
  ScrollView,
  StatusBar,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import {
  AI_MODEL,
  ChatMessage,
  InboxPage,
  MeasurementReport,
  MonitoringAlert,
  MonitoringReport,
  MonitoringStatus,
  MonitoringSummary,
  createInboxClient,
} from "@ai-inbox/shared";

const apiBase =
  process.env.EXPO_PUBLIC_API_BASE_URL ?? "http://localhost:8031";

const toolLabels: Record<string, string> = {
  search_pages: "Поиск",
  filter_pages: "Фильтр",
  get_page: "Чтение заметки",
  count_tasks: "Подсчёт задач",
  rag_search: "Поиск по тексту",
  create_page: "Новая заметка",
  create_pages: "Новые заметки",
  update_page: "Правка заметки",
  add_task: "Новая задача",
  add_tasks: "Новые задачи",
  update_task: "Правка задачи",
  monitoring_summary: "Сводка мониторинга",
  monitoring_requests: "Запросы мониторинга",
  monitoring_errors: "Ошибки мониторинга",
  monitoring_alerts: "Тревоги мониторинга",
};

export default function App() {
  const [token, setToken] = useState("");
  const [loginName, setLoginName] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [loginBusy, setLoginBusy] = useState(false);
  const [loginError, setLoginError] = useState("");

  const [pages, setPages] = useState<InboxPage[]>([]);
  const [selected, setSelected] = useState<InboxPage | null>(null);
  const [selectedTaskId, setSelectedTaskId] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [chatError, setChatError] = useState("");
  const [monitor, setMonitor] = useState<MonitoringSummary | null>(null);
  const [monitorStatus, setMonitorStatus] = useState<MonitoringStatus | null>(null);
  const [monitorReports, setMonitorReports] = useState<MonitoringReport[]>([]);
  const [monitorAlerts, setMonitorAlerts] = useState<MonitoringAlert[]>([]);
  const [monitorError, setMonitorError] = useState("");
  const [monitorBusy, setMonitorBusy] = useState(false);
  const [measurement, setMeasurement] = useState<MeasurementReport | null>(null);
  const [measureBusy, setMeasureBusy] = useState(false);
  const [measureError, setMeasureError] = useState("");
  const [tab, setTab] = useState<"capture" | "notes" | "links" | "assistant" | "monitoring">("capture");

  const api = useMemo(() => createInboxClient({ baseUrl: apiBase, token }), [token]);

  useEffect(() => {
    setSelectedTaskId("");
  }, [selected?.id, selected?.updated_at]);

  useEffect(() => {
    if (!token) return;
    let alive = true;
    const sync = () => {
      if (chatBusy) return;
      api
        .chatHistory()
        .then((items) => {
          if (alive) setChatMessages(items);
        })
        .catch(() => {
          // история догрузится при следующем опросе
        });
    };
    sync();
    const timer = setInterval(sync, 4000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [api, token, chatBusy]);

  useEffect(() => {
    if (!token) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const refresh = async () => {
      try {
        const [summary, status, reports, alerts] = await Promise.all([
          api.monitoringSummary("24h"),
          api.monitoringStatus(),
          api.monitoringReports(3),
          api.monitoringAlerts(5),
        ]);
        if (!alive) return;
        setMonitor(summary);
        setMonitorStatus(status);
        setMonitorReports(reports);
        setMonitorAlerts(alerts);
        setMonitorError("");
      } catch {
        if (alive) setMonitorError("Мониторинг пока недоступен.");
      } finally {
        if (alive) timer = setTimeout(() => void refresh(), 15000);
      }
    };
    void refresh();
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, [api, token]);

  const runMeasurements = async () => {
    if (measureBusy) return;
    setMeasureBusy(true);
    setMeasureError("");
    try {
      setMeasurement(await api.monitoringMeasure());
    } catch (err) {
      setMeasureError(err instanceof Error ? err.message : "Не удалось выполнить замеры");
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
      const [summary, status, reports, alerts] = await Promise.all([
        api.monitoringSummary("24h"), api.monitoringStatus(),
        api.monitoringReports(3), api.monitoringAlerts(5),
      ]);
      setMonitor(summary); setMonitorStatus(status);
      setMonitorReports(reports); setMonitorAlerts(alerts);
    } catch (err) {
      setMonitorError(err instanceof Error ? err.message : "Не удалось сформировать сводку");
    } finally {
      setMonitorBusy(false);
    }
  };

  useEffect(() => {
    if (!token) return;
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
      .catch((err: Error) => {
        if (!alive) return;
        setToken("");
        setError(err.message);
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
      const session = await createInboxClient({ baseUrl: apiBase }).login({
        username: loginName.trim(),
        password: loginPassword,
      });
      setToken(session.access_token);
      setLoginPassword("");
      setError("");
      setChatError("");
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
    setToken("");
    setPages([]);
    setSelected(null);
    setChatMessages([]);
    setChatInput("");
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
      setError(err instanceof Error ? err.message : "Ошибка Personal Notion");
    } finally {
      setBusy(false);
    }
  };

  const sendChat = async () => {
    const message = chatInput.trim();
    if (!message || chatBusy) return;
    const history = chatMessages.slice(-10);
    setChatBusy(true);
    setChatError("");
    setChatInput("");
    setChatMessages((current) => [...current, { role: "user", content: message }]);
    try {
      await api.chat(message, history);
      setChatMessages(await api.chatHistory());
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "AI-ответ недоступен");
      try {
        setChatMessages(await api.chatHistory());
      } catch {
        // оставляем локальное состояние
      }
    } finally {
      setChatBusy(false);
    }
  };

  const refresh = async (focus?: string) => {
    const [items, history] = await Promise.all([api.listPages(), api.chatHistory()]);
    setPages(items);
    setChatMessages(history);
    setSelected((current) => items.find((p) => p.id === (focus ?? current?.id)) ?? items[0] ?? null);
  };

  const lastAction = chatMessages.at(-1)?.action;

  const decide = async (approve: boolean) => {
    if (!lastAction || chatBusy) return;
    setChatBusy(true);
    setChatError("");
    try {
      const result = await api.decide(lastAction.id, approve);
      await refresh(result.page?.id);
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Не удалось подтвердить действие");
    } finally {
      setChatBusy(false);
    }
  };

  const confirmDelete = (taskId?: string) => {
    if (!selected) return;
    const title = taskId ? "Удалить задачу?" : "Удалить заметку?";
    Alert.alert(title, "Это действие нельзя отменить.", [
      { text: "Отмена", style: "cancel" },
      {
        text: "Удалить",
        style: "destructive",
        onPress: () => {
          void (async () => {
            try {
              await api.deleteItem(selected, taskId);
              setSelectedTaskId("");
              await refresh(selected.id);
            } catch (err) {
              setError(err instanceof Error ? err.message : "Не удалось удалить");
            }
          })();
        },
      },
    ]);
  };

  const confirmDeleteAll = () => {
    Alert.alert("Удалить всё?", "Заметки, задачи и история чата будут удалены без возможности отмены.", [
      { text: "Отмена", style: "cancel" },
      {
        text: "Удалить всё",
        style: "destructive",
        onPress: () => {
          void (async () => {
            try {
              await api.deleteAll();
              setPages([]);
              setSelected(null);
              setSelectedTaskId("");
              setChatMessages([]);
              setChatInput("");
            } catch (err) {
              setError(err instanceof Error ? err.message : "Не удалось очистить");
            }
          })();
        },
      },
    ]);
  };

  if (!token) {
    return (
      <SafeAreaView style={styles.safe}>
        <StatusBar barStyle="light-content" />
        <KeyboardAvoidingView
          style={styles.flex}
          behavior={Platform.OS === "ios" ? "padding" : undefined}
        >
          <ScrollView contentContainerStyle={styles.authContent} keyboardShouldPersistTaps="handled">
            <Text style={styles.eyebrow}>PERSONAL NOTION</Text>
            <Text style={styles.title}>Вход в рабочее пространство</Text>
            <Text style={styles.caption}>Доступ только для владельца аккаунта · {AI_MODEL}</Text>
            <View style={styles.capture}>
              <Text style={styles.fieldLabel}>Логин</Text>
              <TextInput
                value={loginName}
                onChangeText={setLoginName}
                autoCapitalize="none"
                autoCorrect={false}
                placeholder="Логин"
                placeholderTextColor="#6f6b65"
                style={styles.input}
              />
              <Text style={styles.fieldLabel}>Пароль</Text>
              <TextInput
                value={loginPassword}
                onChangeText={setLoginPassword}
                secureTextEntry
                placeholder="Пароль"
                placeholderTextColor="#6f6b65"
                style={styles.input}
              />
              <Pressable
                onPress={() => void login()}
                disabled={loginBusy || !loginName.trim() || !loginPassword}
                style={[styles.button, (loginBusy || !loginName.trim() || !loginPassword) && styles.buttonDisabled]}
              >
                {loginBusy ? (
                  <ActivityIndicator color="#21170e" />
                ) : (
                  <Text style={styles.buttonText}>Войти</Text>
                )}
              </Pressable>
            </View>
            {!!loginError && <Text style={styles.error}>{loginError}</Text>}
          </ScrollView>
        </KeyboardAvoidingView>
      </SafeAreaView>
    );
  }

  return (
    <SafeAreaView style={styles.safe}>
      <StatusBar barStyle="light-content" />
      <KeyboardAvoidingView
        style={styles.flex}
        behavior={Platform.OS === "ios" ? "padding" : undefined}
      >
        <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
          <View style={styles.headerRow}>
            <View>
              <Text style={styles.eyebrow}>PERSONAL NOTION</Text>
              <Text style={styles.title}>Входящие, которые сами становятся структурой</Text>
            </View>
            <Pressable onPress={() => void logout()} style={styles.logout}>
              <Text style={styles.logoutText}>Выйти</Text>
            </Pressable>
          </View>
          <Text style={styles.caption}>Модель: {AI_MODEL} · ключ остаётся на сервере</Text>
          <View style={styles.tabsRow}>
            {([
              ["capture", "Внести"],
              ["notes", "Заметки"],
              ["links", "Связи"],
              ["assistant", "Помощник"],
              ["monitoring", "Мониторинг"],
            ] as const).map(([key, label]) => (
              <Pressable
                key={key}
                onPress={() => setTab(key)}
                style={[styles.tabButton, key === "monitoring" && styles.tabQuiet, tab === key && styles.tabActive]}
              >
                <Text style={[styles.tabText, tab === key && styles.tabTextActive]}>{label}</Text>
              </Pressable>
            ))}
          </View>

          {tab === "capture" && <View style={styles.capture}>
            <TextInput
              value={text}
              onChangeText={setText}
              placeholder="Заметка или задачи… Несколько заметок разделяйте строкой ---"
              placeholderTextColor="#6f6b65"
              multiline
              style={styles.input}
            />
            <Pressable
              onPress={() => void submit()}
              disabled={busy || !text.trim()}
              style={[styles.button, (busy || !text.trim()) && styles.buttonDisabled]}
            >
              {busy ? (
                <ActivityIndicator color="#21170e" />
              ) : (
                <Text style={styles.buttonText}>Разобрать в Inbox</Text>
              )}
            </Pressable>
          </View>}
          {!!error && <Text style={styles.error}>{error}</Text>}

          {tab === "links" && <ButterflyPanel api={api} pages={pages} refresh={refresh} />}

          {tab === "assistant" && <View style={styles.chatBox}>
            <Text style={styles.sectionLabel}>AI-ЧАТ · {AI_MODEL}</Text>
            {chatMessages.map((message, index) => (
              <View key={`${message.role}-${index}`} style={styles.chatMessage}>
                <Text style={styles.chatRole}>{message.role === "user" ? "Вы" : "AI"}</Text>
                <Text style={styles.chatText}>{message.content}</Text>
                {!!message.tools?.length && (
                  <Text style={styles.agentMeta}>
                    {message.tools.map((tool) => toolLabels[tool] ?? tool).join(" → ")}
                  </Text>
                )}
                {!!message.sources?.length && (
                  <View style={styles.sources}>
                    <Text style={styles.agentMeta}>Источники · {message.sources.length}</Text>
                    {message.sources.map((source, sourceIndex) => (
                      <Text key={`${source.page_id}-${sourceIndex}`} style={styles.sourceText}>
                        {source.title}: {source.fragment}
                      </Text>
                    ))}
                  </View>
                )}
              </View>
            ))}
            {lastAction && (
              <View style={styles.confirmBox}>
                <Text style={styles.confirmTitle}>Подтвердите изменение</Text>
                <Text style={styles.chatText}>{lastAction.preview}</Text>
                <View style={styles.confirmRow}>
                  <Pressable
                    onPress={() => void decide(true)}
                    disabled={chatBusy}
                    style={[styles.button, styles.confirmButton]}
                  >
                    <Text style={styles.buttonText}>Подтвердить</Text>
                  </Pressable>
                  <Pressable
                    onPress={() => void decide(false)}
                    disabled={chatBusy}
                    style={[styles.button, styles.cancelButton]}
                  >
                    <Text style={styles.cancelText}>Отменить</Text>
                  </Pressable>
                </View>
              </View>
            )}
            <TextInput
              value={chatInput}
              onChangeText={setChatInput}
              placeholder="Напишите сообщение AI…"
              placeholderTextColor="#6f6b65"
              style={styles.input}
            />
            <Pressable
              onPress={() => void sendChat()}
              disabled={chatBusy || !chatInput.trim()}
              style={[styles.button, (chatBusy || !chatInput.trim()) && styles.buttonDisabled]}
            >
              {chatBusy ? (
                <ActivityIndicator color="#21170e" />
              ) : (
                <Text style={styles.buttonText}>Отправить</Text>
              )}
            </Pressable>
            {!!chatError && <Text style={styles.error}>{chatError}</Text>}
          </View>}

          {tab === "notes" && <>
          <Text style={styles.sectionLabel}>INBOX · {pages.length}</Text>
          <FlatList
            data={pages}
            keyExtractor={(item) => item.id}
            scrollEnabled={false}
            renderItem={({ item }) => (
              <Pressable
                onPress={() => setSelected(item)}
                style={[styles.pageItem, selected?.id === item.id && styles.pageItemActive]}
              >
                <Text style={styles.pageTitle}>{item.title}</Text>
                <Text style={styles.pageSummary} numberOfLines={1}>
                  {item.summary}
                </Text>
              </Pressable>
            )}
          />

          {selected && (
            <View style={styles.page}>
              <View style={styles.tags}>
                {selected.tags.map((tag) => (
                  <Text key={tag} style={styles.tag}>
                    {tag}
                  </Text>
                ))}
              </View>
              <Text style={styles.pageHeading}>{selected.title}</Text>
              {selected.blocks.map((block) => (
                <View key={block.id} style={styles.block}>
                  {block.type === "heading" ? (
                    <Text style={styles.blockHeading}>{block.text}</Text>
                  ) : block.type === "task" ? (
                    <Pressable onPress={() => setSelectedTaskId((current) => current === block.id ? "" : block.id)}>
                      <Text style={[styles.task, selectedTaskId === block.id && styles.taskSelected]}>
                        ☐ {block.text}
                      </Text>
                    </Pressable>
                  ) : (
                    <Text style={styles.paragraph}>{block.text}</Text>
                  )}
                </View>
              ))}
              <Text style={styles.pageFooter}>
                {selected.blocks.filter((block) => block.type === "task").length} задач · {selected.id}
              </Text>
              <View style={styles.deleteRow}>
                <Pressable
                  onPress={() => confirmDelete(selectedTaskId)}
                  disabled={!selectedTaskId}
                  style={[styles.deleteButton, !selectedTaskId && styles.buttonDisabled]}
                >
                  <Text style={styles.deleteText}>Удалить задачу</Text>
                </Pressable>
                <Pressable onPress={() => confirmDelete()} style={styles.deleteButton}>
                  <Text style={styles.deleteText}>Удалить заметку</Text>
                </Pressable>
                <Pressable onPress={confirmDeleteAll} style={styles.deleteButton}>
                  <Text style={styles.deleteText}>Удалить всё</Text>
                </Pressable>
              </View>
            </View>
          )}
          </>}
          {tab === "monitoring" && <View style={styles.monitorCard}>
            <View style={styles.monitorHead}>
              <Text style={styles.sectionLabel}>МОНИТОРИНГ · PROMETHEUS</Text>
              <Text style={styles.monitorMuted}>
                {monitorStatus?.watcher.enabled ? "наблюдатель активен" : "наблюдатель выключен"}
              </Text>
            </View>
            {monitor && (
              <Text style={styles.monitorLine}>
                Запросов: {monitor.requests} · ошибок: {monitor.errors} ({(monitor.error_rate * 100).toFixed(1)}%){"\n"}
                Расход: ${monitor.cost_usd.toFixed(4)} · токенов: {monitor.total_tokens}{"\n"}
                Среднее: {monitor.avg_duration_ms} мс · p95: {monitor.p95_duration_ms} мс
              </Text>
            )}
            {!!monitor?.tools.length && (
              <Text style={styles.monitorMuted}>
                Инструменты: {monitor.tools.map((item) => `${item.tool} ×${item.count}`).join(", ")}
              </Text>
            )}
            {!!monitorAlerts.length && (
              <Text style={styles.monitorAlert}>
                Тревога: {monitorAlerts[0].message}
              </Text>
            )}
            {!!monitorReports[0] && (
              <Text style={styles.monitorReport}>{monitorReports[0].text}</Text>
            )}
            <Pressable
              onPress={() => void generateMonitoringReport()}
              disabled={monitorBusy}
              style={[styles.deleteButton, monitorBusy && styles.buttonDisabled]}
            >
              <Text style={styles.monitorButtonText}>
                {monitorBusy ? "Собираю сводку…" : "Сформировать сводку"}
              </Text>
            </Pressable>
            <Pressable
              onPress={() => void runMeasurements()}
              disabled={measureBusy}
              style={[styles.deleteButton, measureBusy && styles.buttonDisabled]}
            >
              <Text style={styles.monitorButtonText}>
                {measureBusy ? "Измеряю…" : "Замерить"}
              </Text>
            </Pressable>
            {measurement && (
              <Text style={styles.monitorLine}>
                Замеры: {measurement.current.requests} запросов · ошибок {measurement.current.errors}{"\n"}
                $/запрос: было ${measurement.comparison.cost_per_request_before.toFixed(6)} → стало ${measurement.comparison.cost_per_request_after.toFixed(6)}{"\n"}
                Кэш: {measurement.checks.cache.hits} попаданий · экономия ${measurement.checks.cache.saved_cost_usd.toFixed(4)}{"\n"}
                Очередь: avg {measurement.checks.reliability.avg_queue_ms} / max {measurement.checks.reliability.max_queue_ms} мс
              </Text>
            )}
            {!!measureError && <Text style={styles.error}>{measureError}</Text>}
            {!!monitorError && <Text style={styles.error}>{monitorError}</Text>}
          </View>}
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: "#191817" },
  flex: { flex: 1 },
  content: { padding: 20, paddingBottom: 48 },
  authContent: { padding: 20, paddingTop: 56, paddingBottom: 48 },
  headerRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start", gap: 10 },
  logout: { borderWidth: 1, borderColor: "#3a3530", borderRadius: 8, paddingHorizontal: 10, paddingVertical: 7 },
  logoutText: { color: "#bcb7ae", fontSize: 11 },
  eyebrow: { color: "#918e88", fontSize: 10, letterSpacing: 2 },
  title: { color: "#f1eee8", fontSize: 25, lineHeight: 30, fontWeight: "600", marginTop: 10, paddingRight: 4 },
  caption: { color: "#77736d", fontSize: 12, marginTop: 8, marginBottom: 20 },
  fieldLabel: { color: "#8f8a82", fontSize: 11, marginTop: 4, marginBottom: 4 },
  capture: { backgroundColor: "#211f1d", borderColor: "#38332d", borderWidth: 1, borderRadius: 14, padding: 14 },
  input: { color: "#efede8", minHeight: 44, textAlignVertical: "top", fontSize: 14, lineHeight: 21 },
  button: { backgroundColor: "#f2a65a", borderRadius: 8, padding: 12, alignItems: "center", marginTop: 10 },
  buttonDisabled: { opacity: 0.45 },
  buttonText: { color: "#21170e", fontWeight: "700", fontSize: 13 },
  error: { color: "#ed8c8c", fontSize: 12, marginTop: 10 },
  chatBox: { backgroundColor: "#1d1c1a", borderColor: "#2d2b28", borderWidth: 1, borderRadius: 14, padding: 14, marginTop: 18 },
  chatMessage: { backgroundColor: "#211f1c", borderRadius: 8, padding: 9, marginTop: 8 },
  chatRole: { color: "#a58b6d", fontSize: 10, letterSpacing: 1 },
  chatText: { color: "#d8d4cd", fontSize: 13, lineHeight: 19, marginTop: 4 },
  sectionLabel: { color: "#77746f", fontSize: 10, letterSpacing: 1.5, marginTop: 16, marginBottom: 8 },
  pageItem: { padding: 12, borderRadius: 8, marginBottom: 5 },
  pageItemActive: { backgroundColor: "#2b2926" },
  pageTitle: { color: "#dedbd5", fontSize: 14, fontWeight: "500" },
  pageSummary: { color: "#77746f", fontSize: 11, marginTop: 3 },
  page: { backgroundColor: "#1d1c1a", borderColor: "#2d2b28", borderWidth: 1, borderRadius: 14, padding: 18, marginTop: 16 },
  tags: { flexDirection: "row", flexWrap: "wrap", gap: 6, marginBottom: 12 },
  tag: { color: "#c7a477", backgroundColor: "#2c241d", borderRadius: 99, paddingHorizontal: 8, paddingVertical: 4, fontSize: 10 },
  pageHeading: { color: "#f1eee8", fontSize: 23, fontWeight: "600", marginBottom: 14 },
  block: { marginBottom: 10 },
  blockHeading: { color: "#efede8", fontSize: 18, fontWeight: "500" },
  paragraph: { color: "#c9c5be", fontSize: 14, lineHeight: 21 },
  task: { color: "#dedbd5", fontSize: 13, backgroundColor: "#211f1c", borderRadius: 7, padding: 9 },
  pageFooter: { color: "#6f6b65", fontSize: 10, marginTop: 14, fontFamily: Platform.OS === "ios" ? "Menlo" : "monospace" },
  agentMeta: { color: "#a58b6d", fontSize: 10, marginTop: 5, lineHeight: 15 },
  sources: { marginTop: 4, borderLeftWidth: 2, borderLeftColor: "#4d4134", paddingLeft: 8 },
  sourceText: { color: "#aaa59d", fontSize: 10, lineHeight: 15, marginTop: 3 },
  confirmBox: { backgroundColor: "#26231f", borderColor: "#4d4134", borderWidth: 1, borderRadius: 9, padding: 10, marginTop: 10 },
  confirmTitle: { color: "#f2a65a", fontSize: 12, fontWeight: "700" },
  confirmRow: { flexDirection: "row", gap: 8 },
  confirmButton: { flex: 1 },
  cancelButton: { flex: 1, backgroundColor: "#2c2925" },
  cancelText: { color: "#d8d4cd", fontSize: 12, fontWeight: "600" },
  taskSelected: { borderColor: "#f2a65a", borderWidth: 1 },
  deleteRow: { flexDirection: "row", flexWrap: "wrap", gap: 6, marginTop: 12 },
  deleteButton: { borderWidth: 1, borderColor: "#4a3d3d", borderRadius: 7, paddingHorizontal: 8, paddingVertical: 7 },
  deleteText: { color: "#ed9c9c", fontSize: 10 },
  monitorCard: { backgroundColor: "#1d1c1a", borderColor: "#2d2b28", borderWidth: 1, borderRadius: 14, padding: 14, marginTop: 18 },
  monitorHead: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: 8 },
  monitorMuted: { color: "#9c9387", fontSize: 10, marginTop: 4 },
  monitorLine: { color: "#d8d4cd", fontSize: 12, lineHeight: 18, marginTop: 8 },
  monitorAlert: { color: "#f0b5ad", backgroundColor: "#33201e", borderRadius: 7, padding: 8, fontSize: 11, marginTop: 8 },
  monitorReport: { color: "#d9cbbb", backgroundColor: "#161412", borderRadius: 7, padding: 8, fontSize: 10, lineHeight: 15, marginTop: 8 },
  monitorButtonText: { color: "#f2d7b4", fontSize: 11 },
  tabsRow: { flexDirection: "row", flexWrap: "wrap", gap: 4, backgroundColor: "#1d1c1a", borderColor: "#2d2b28", borderWidth: 1, borderRadius: 10, padding: 4, marginTop: 4 },
  tabButton: { borderRadius: 7, paddingHorizontal: 10, paddingVertical: 7 },
  tabActive: { backgroundColor: "#2c2722" },
  tabQuiet: { marginLeft: "auto" },
  tabText: { color: "#8f8a82", fontSize: 11 },
  tabTextActive: { color: "#f2a65a", fontWeight: "600" },
});
