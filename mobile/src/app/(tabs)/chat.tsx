import { useRouter } from 'expo-router';
import { useHeaderHeight } from 'expo-router/react-navigation';
import { Fragment, useEffect, useRef, useState, type ComponentRef } from 'react';
import { KeyboardAvoidingView, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import type { ChatAction, ChatLanguage } from '../../api/types';
import { useAppointmentChanges } from '../../appointments/ChangesContext';
import { CardRenderer } from '../../chat/cards/CardRenderer';
import { LanguageSelector } from '../../chat/LanguageSelector';
import { MessageBubble } from '../../chat/MessageBubble';
import { useConversation } from '../../chat/useConversation';
import { ActionButton, colors, LoadState } from '../../components/ui';
import { usePatients } from '../../patients/PatientContext';
import { getChatLanguage, saveChatLanguage } from '../../storage/chatLanguage';

export default function ChatScreen() {
  const { patients, selected, reload, error } = usePatients();
  const headerHeight = useHeaderHeight();
  const [chosen, setChosen] = useState<ChatLanguage | null>(null);
  const language = chosen ?? 'en';

  useEffect(() => {
    // A choice made before the stored one was read wins.
    void getChatLanguage().then((stored) => setChosen((current) => current ?? stored));
  }, []);

  const changeLanguage = (next: ChatLanguage) => {
    setChosen(next);
    void saveChatLanguage(next);
  };

  return (
    <KeyboardAvoidingView style={styles.screen} behavior="padding" keyboardVerticalOffset={headerHeight}>
      <LanguageSelector language={language} onChange={changeLanguage} />
      {selected ? (
        // The key gives every patient an own conversation, also while a request is running.
        <Conversation key={selected.id} patientId={selected.id} language={language} />
      ) : (
        <LoadState
          loading={!patients && !error}
          error={error}
          empty
          emptyText="No patients found."
          onRetry={() => void reload()}
        >
          {null}
        </LoadState>
      )}
    </KeyboardAvoidingView>
  );
}

function Conversation({ patientId, language }: { patientId: number; language: ChatLanguage }) {
  const chat = useConversation(patientId, language);
  const { messages, quickReplies, action, loading, sending } = chat;
  const openScreen = useOpenScreen();
  const busy = loading || sending;

  // So that My Appointments loads again.
  const { changed } = useAppointmentChanges();
  const booked = messages.filter(({ cards }) => cards?.some(({ type }) => type === 'booking_confirmed')).length;
  useEffect(() => {
    if (booked) changed();
  }, [booked, changed]);

  const scroll = useRef<ComponentRef<typeof ScrollView>>(null);
  const showNewest = () => scroll.current?.scrollToEnd({ animated: false });

  return (
    <>
      <ScrollView
        ref={scroll}
        testID="chat-scroll"
        style={styles.screen}
        contentContainerStyle={styles.list}
        keyboardShouldPersistTaps="handled"
        onContentSizeChange={showNewest}
        onLayout={showNewest} // the keyboard opened or closed
      >
        <LoadState
          loading={loading}
          error={chat.loadError}
          empty={!messages.length}
          emptyText="No messages yet. Ask the assistant a question."
          onRetry={chat.reload}
        >
          {null}
        </LoadState>
        {messages.map((message, index) => (
          <Fragment key={message.key}>
            <MessageBubble message={message} onRetry={() => chat.retry(message)} retryDisabled={busy} />
            {message.cards?.map((card, position) => (
              <CardRenderer
                key={position}
                card={card}
                // The choices on earlier cards no longer apply.
                disabled={busy || index < messages.length - 1}
                onTap={chat.sendTap}
              />
            ))}
          </Fragment>
        ))}
        {sending && (
          <Text accessibilityLiveRegion="polite" style={styles.typing}>
            typing...
          </Text>
        )}
        {quickReplies.length > 0 && (
          <View style={styles.chips}>
            {quickReplies.map((item) => (
              <Pressable
                key={item.id}
                accessibilityRole="button"
                accessibilityLabel={item.title}
                onPress={() => chat.sendQuickReply(item)}
                style={({ pressed }) => [styles.chip, pressed && styles.pressed]}
              >
                <Text style={styles.chipText}>{item.title}</Text>
              </Pressable>
            ))}
          </View>
        )}
        {action && <ActionButton title={action.title} onPress={() => openScreen(action)} />}
      </ScrollView>
      {chat.sendError && <Text style={styles.error}>{chat.sendError.message}</Text>}
      <View style={styles.composer}>
        <TextInput
          style={styles.input}
          accessibilityLabel="Message"
          placeholder="Type a message"
          placeholderTextColor="#6B7280"
          multiline
          maxLength={1000} // the server's limit
          value={chat.draft}
          onChangeText={chat.setDraft}
        />
        <ActionButton title="Send" onPress={chat.sendDraft} disabled={busy} />
      </View>
    </>
  );
}

function useOpenScreen() {
  const router = useRouter();
  return ({ booking_id }: ChatAction) => {
    // With the anchor, Back leads to the first screen of that tab.
    if (booking_id) {
      router.push({ pathname: '/appointments/reschedule/[id]', params: { id: booking_id } }, { withAnchor: true });
    } else router.navigate('/appointments');
  };
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  list: { flexGrow: 1, paddingHorizontal: 16, paddingBottom: 12, gap: 10 },
  typing: { color: colors.muted, fontStyle: 'italic' },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: {
    maxWidth: '100%',
    paddingHorizontal: 14,
    paddingVertical: 10,
    borderRadius: 20,
    borderWidth: 1,
    borderColor: colors.primary,
    backgroundColor: colors.card,
  },
  pressed: { opacity: 0.6 },
  chipText: { color: colors.primary, fontSize: 15, fontWeight: '600' },
  error: { paddingHorizontal: 16, paddingVertical: 6, color: colors.error, textAlign: 'center' },
  composer: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    gap: 8,
    padding: 12,
    borderTopWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
  },
  input: {
    flex: 1,
    maxHeight: 120,
    paddingHorizontal: 12,
    paddingVertical: 12,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    backgroundColor: colors.background,
    color: colors.text,
    fontSize: 16,
  },
});
