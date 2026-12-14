import { useEffect, useState } from "react";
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
import { InboxPage, createInboxClient } from "@ai-inbox/shared";

const apiBase =
  process.env.EXPO_PUBLIC_API_BASE_URL ?? "http://localhost:8031";
const api = createInboxClient({ baseUrl: apiBase });

export default function App() {
  const [pages, setPages] = useState<InboxPage[]>([]);
  const [selected, setSelected] = useState<InboxPage | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .listPages()
      .then((items) => {
        setPages(items);
        setSelected(items[0] ?? null);
      })
      .catch((err: Error) => setError(err.message));
  }, []);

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
      setError(err instanceof Error ? err.message : "Ошибка AI Inbox");
    } finally {
      setBusy(false);
    }
  };

  return (
    <SafeAreaView style={styles.safe}>
      <StatusBar barStyle="light-content" />
      <KeyboardAvoidingView
        style={styles.flex}
        behavior={Platform.OS === "ios" ? "padding" : undefined}
      >
        <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
          <Text style={styles.eyebrow}>PERSONAL NOTION</Text>
          <Text style={styles.title}>Входящие, которые сами становятся структурой</Text>
          <Text style={styles.caption}>Тот же API, что и в вебе · ключ остаётся на сервере</Text>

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
              onPress={submit}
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
  eyebrow: { color: "#918e88", fontSize: 10, letterSpacing: 2 },
  title: { color: "#f1eee8", fontSize: 28, lineHeight: 32, fontWeight: "600", marginTop: 10 },
  caption: { color: "#77736d", fontSize: 12, marginTop: 8, marginBottom: 20 },
  capture: { backgroundColor: "#211f1d", borderColor: "#38332d", borderWidth: 1, borderRadius: 14, padding: 14 },
  input: { color: "#efede8", minHeight: 92, textAlignVertical: "top", fontSize: 14, lineHeight: 21 },
  button: { backgroundColor: "#f2a65a", borderRadius: 8, padding: 12, alignItems: "center", marginTop: 10 },
  buttonDisabled: { opacity: 0.45 },
  buttonText: { color: "#21170e", fontWeight: "700", fontSize: 13 },
  error: { color: "#ed8c8c", fontSize: 12, marginTop: 10 },
  sectionLabel: { color: "#77746f", fontSize: 10, letterSpacing: 1.5, marginTop: 24, marginBottom: 8 },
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
