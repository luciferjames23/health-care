import { useHeaderHeight } from 'expo-router/react-navigation';
import { Fragment, useEffect, useRef, type ComponentRef } from 'react';
import { KeyboardAvoidingView, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { useAccount } from '../../account/AccountContext';
import { errorText } from '../../api/errors';
import type { ChatCard, ChatLanguage } from '../../api/types';
import { useAppointmentChanges } from '../../appointments/ChangesContext';
import { CardRenderer } from '../../chat/cards/CardRenderer';
import { LanguageSelector } from '../../chat/LanguageSelector';
import { MessageBubble } from '../../chat/MessageBubble';
import { takeQuestion, useWaitingQuestion } from '../../chat/question';
import { useConversation } from '../../chat/useConversation';
import { ActionButton, colors, LoadState } from '../../components/ui';
import { DEV_BUILD } from '../../config';
import { usePatients } from '../../patients/PatientContext';
import { DevLine, useTheme } from '../../ui';

export default function ChatScreen() {
  const { patients, selected, reload, error } = usePatients();
  const headerHeight = useHeaderHeight();
  const { language, t } = useAccount();

  return (
    <KeyboardAvoidingView style={styles.screen} behavior="padding" keyboardVerticalOffset={headerHeight}>
      <LanguageSelector />
      {selected ? (
        // The key gives every patient an own conversation, also while a request is running.
        <Conversation key={selected.id} patientId={selected.id} language={language} />
      ) : (
        <LoadState
          loading={!patients && !error}
          error={error}
          empty
          emptyText={t('noPatients')}
          onRetry={() => void reload()}
        >
          {null}
        </LoadState>
      )}
    </KeyboardAvoidingView>
  );
}

function Conversation({ patientId, language }: { patientId: number; language: ChatLanguage }) {
  const { t } = useAccount();
  const { primary } = useTheme();
  const chat = useConversation(patientId, language);
  const { messages, quickReplies, loading, sending } = chat;
  const busy = loading || sending;

  // So that My Appointments loads again.
  const { changed } = useAppointmentChanges();
  const changes = messages.filter(({ cards }) => cards?.some(isChange)).length;
  useEffect(() => {
    if (changes) changed();
  }, [changes, changed]);

  // Asked on Home. Not for another patient: then it is dropped.
  const question = useWaitingQuestion();
  const { ask } = chat;
  useEffect(() => {
    if (!question || busy) return;
    const taken = takeQuestion();
    if (taken?.patientId === patientId) ask(taken);
  }, [question, busy, patientId, ask]);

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
          emptyText={t('noMessages')}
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
            {t('typing')}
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
                style={({ pressed }) => [styles.chip, { borderColor: primary }, pressed && styles.pressed]}
              >
                <Text style={[styles.chipText, { color: primary }]}>{item.title}</Text>
              </Pressable>
            ))}
          </View>
        )}
      </ScrollView>
      {chat.sendError && <Text style={styles.error}>{errorText(chat.sendError, t)}</Text>}
      <View style={styles.composer}>
        <TextInput
          style={styles.input}
          accessibilityLabel={t('message')}
          placeholder={t('typeMessage')}
          placeholderTextColor="#6B7280"
          multiline
          maxLength={1000} // the server's limit
          value={chat.draft}
          onChangeText={chat.setDraft}
        />
        <ActionButton title={t('send')} onPress={chat.sendDraft} disabled={busy} />
      </View>
      {__DEV__ && <DevLine>Build {DEV_BUILD}</DevLine>}
    </>
  );
}

/** An appointment was booked, rescheduled or cancelled. */
function isChange(card: ChatCard) {
  return (
    card.type === 'booking_confirmed' ||
    (card.type === 'appointment_actions' && card.appointment.status === 'CANCELLED')
  );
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
    backgroundColor: colors.card,
  },
  pressed: { opacity: 0.6 },
  chipText: { fontSize: 15, fontWeight: '600' },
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
