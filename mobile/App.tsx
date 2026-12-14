import { useEffect, useMemo, useState } from "react";
import {
  ActivityIndicator,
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
  createInboxClient,
} from "@ai-inbox/shared";

const apiBase =
  process.env.EXPO_PUBLIC_API_BASE_URL ?? "http://localhost:8031";

export default function App() {
  const [token, setToken] = useState("");
  const [loginName, setLoginName] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [loginBusy, setLoginBusy] = useState(false);
  const [loginError, setLoginError] = useState("");

  const [pages, setPages] = useState<InboxPage[]>([]);
  const [selected, setSelected] = useState<InboxPage | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [chatError, setChatError] = useState("");

  const api = useMemo(() => createInboxClient({ baseUrl: apiBase, token }), [token]);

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
      const page = await api.createPage({ text: text.trim() });
      setPages((current) => [page, ...current]);
      setSelected(page);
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

          <View style={styles.capture}>
            <TextInput
              value={text}
              onChangeText={setText}
              placeholder="Вставьте заметку или список задач…"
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
          </View>
          {!!error && <Text style={styles.error}>{error}</Text>}

          <View style={styles.chatBox}>
            <Text style={styles.sectionLabel}>AI-ЧАТ · {AI_MODEL}</Text>
            {chatMessages.map((message, index) => (
              <View key={`${message.role}-${index}`} style={styles.chatMessage}>
                <Text style={styles.chatRole}>{message.role === "user" ? "Вы" : "AI"}</Text>
                <Text style={styles.chatText}>{message.content}</Text>
              </View>
            ))}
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
          </View>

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
                    <Text style={styles.task}>☐ {block.text}</Text>
                  ) : (
                    <Text style={styles.paragraph}>{block.text}</Text>
                  )}
                </View>
              ))}
              <Text style={styles.pageFooter}>
                {selected.blocks.filter((block) => block.type === "task").length} задач · {selected.id}
              </Text>
            </View>
          )}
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
});
