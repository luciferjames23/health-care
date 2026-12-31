import { Fragment, useEffect, useRef, useState, type ComponentRef } from 'react';
import {
  KeyboardAvoidingView,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  useWindowDimensions,
  View,
  type NativeScrollEvent,
  type NativeSyntheticEvent,
} from 'react-native';

import { useAccount } from '../../account/AccountContext';
import { errorText } from '../../api/errors';
import type { ChatCard, ChatLanguage } from '../../api/types';
import { useAppointmentChanges } from '../../appointments/ChangesContext';
import { CardRenderer } from '../../chat/cards/CardRenderer';
import { ChatHeader } from '../../chat/ChatHeader';
import { MessageBubble } from '../../chat/MessageBubble';
import { takeQuestion, useWaitingQuestion } from '../../chat/question';
import { placeOf } from '../../chat/timeline';
import { TypingIndicator } from '../../chat/TypingIndicator';
import { useConversation } from '../../chat/useConversation';
import { Welcome } from '../../chat/Welcome';
import { LoadState } from '../../components/ui';
import { DEV_BUILD } from '../../config';
import { formatMessageDay } from '../../formatDate';
import { useNow } from '../../home/useNow';
import { useRtl } from '../../i18n/LanguageContext';
import { usePatients } from '../../patients/PatientContext';
import { Chip, DevLine, IconButton, palette, radius, space, TOUCH, type } from '../../ui';

/** Further than this above the newest message, new content does not move the list. */
const NEAR_END = 120;

export default function ChatScreen() {
  const { patients, selected, reload, error } = usePatients();
  const { language, t } = useAccount();
  const [online, setOnline] = useState(true);

  return (
    <KeyboardAvoidingView style={styles.screen} behavior="padding">
      <ChatHeader online={online} />
      {selected ? (
        // The key gives every patient an own conversation, also while a request is running.
        <Conversation key={selected.id} patientId={selected.id} language={language} onOnline={setOnline} />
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

interface ConversationProps {
  patientId: number;
  language: ChatLanguage;
  /** Whether the server could be reached the last time. */
  onOnline: (online: boolean) => void;
}

function Conversation({ patientId, language, onOnline }: ConversationProps) {
  const { t } = useAccount();
  const rtl = useRtl();
  const now = useNow();
  const { height } = useWindowDimensions();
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

  const unanswered = messages.at(-1)?.error;
  const offline = [chat.loadError, chat.sendError, unanswered].some((error) => error?.error_code === 'NETWORK_ERROR');
  useEffect(() => onOnline(!offline), [offline, onOnline]);

  const scroll = useRef<ComponentRef<typeof ScrollView>>(null);
  const atEnd = useRef(true); // for the events; the state is for the button
  const [scrolledUp, setScrolledUp] = useState(false);
  const setAtEnd = (value: boolean) => {
    atEnd.current = value;
    setScrolledUp(!value);
  };
  const showNewest = (animated = false) => scroll.current?.scrollToEnd({ animated });
  const follow = () => {
    // Nobody is moved away from an earlier message that they are reading, unless they send something.
    if (atEnd.current || sending) showNewest();
  };
  const onScroll = ({ nativeEvent }: NativeSyntheticEvent<NativeScrollEvent>) => {
    const { contentSize, contentOffset, layoutMeasurement } = nativeEvent;
    setAtEnd(contentSize.height - contentOffset.y - layoutMeasurement.height <= NEAR_END);
  };

  return (
    <>
      <View style={styles.screen}>
        <ScrollView
          ref={scroll}
          testID="chat-scroll"
          style={styles.screen}
          contentContainerStyle={styles.list}
          keyboardShouldPersistTaps="handled"
          scrollEventThrottle={100}
          onScroll={onScroll}
          onContentSizeChange={follow}
          onLayout={follow} // the keyboard opened or closed
        >
          <LoadState loading={loading} error={chat.loadError} empty={false} emptyText="" onRetry={chat.reload}>
            {!messages.length && <Welcome patientId={patientId} disabled={busy} onAsk={ask} />}
          </LoadState>
          {messages.map((message, index) => {
            const place = placeOf(messages, index);
            return (
              <Fragment key={message.key}>
                {place.newDay && message.time && (
                  <Text style={styles.day}>{formatMessageDay(t, message.time, now)}</Text>
                )}
                <MessageBubble message={message} place={place} onRetry={() => chat.retry(message)} retryDisabled={busy}>
                  {!!message.cards?.length && (
                    <View style={styles.cards}>
                      {message.cards.map((card, position) => (
                        <CardRenderer
                          key={position}
                          card={card}
                          // The choices on earlier cards no longer apply.
                          disabled={busy || index < messages.length - 1}
                          onTap={chat.sendTap}
                        />
                      ))}
                    </View>
                  )}
                </MessageBubble>
              </Fragment>
            );
          })}
          {sending && <TypingIndicator />}
        </ScrollView>
        {scrolledUp && (
          <View style={styles.toEnd}>
            <IconButton icon="chevron-down" label={t('scrollToLatest')} onPress={() => showNewest(true)} filled />
          </View>
        )}
      </View>
      {quickReplies.length > 0 && (
        // Many or large chips scroll, so that the messages keep the most room.
        <ScrollView
          style={[styles.replies, { maxHeight: height * 0.25 }]}
          contentContainerStyle={styles.chips}
          keyboardShouldPersistTaps="handled"
        >
          {quickReplies.map((item) => (
            <Chip key={item.id} label={item.title} onPress={() => chat.sendQuickReply(item)} />
          ))}
        </ScrollView>
      )}
      {chat.sendError && (
        <Text accessibilityLiveRegion="polite" style={styles.error}>
          {errorText(chat.sendError, t)}
        </Text>
      )}
      <View style={styles.composer}>
        <TextInput
          style={[styles.input, { textAlign: rtl ? 'right' : 'left' }]}
          accessibilityLabel={t('message')}
          placeholder={t('typeMessage')}
          placeholderTextColor={palette.placeholder}
          multiline
          maxLength={1000} // the server's limit
          value={chat.draft}
          onChangeText={chat.setDraft}
        />
        <IconButton
          icon="send"
          label={t('send')}
          onPress={chat.sendDraft}
          disabled={busy || !chat.draft.trim()}
          filled
          mirrored={rtl}
        />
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
  list: { flexGrow: 1, padding: space.l, gap: space.s },
  day: {
    ...type.small,
    alignSelf: 'center',
    marginTop: space.s,
    paddingVertical: 2,
    paddingHorizontal: space.m,
    borderRadius: radius.m,
    overflow: 'hidden',
    backgroundColor: palette.divider,
    color: palette.muted,
  },
  cards: { gap: space.m, marginTop: space.xs },
  toEnd: { position: 'absolute', end: space.l, bottom: space.m },
  replies: { flexGrow: 0 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: space.s, paddingHorizontal: space.l, paddingVertical: space.s },
  error: { ...type.small, paddingHorizontal: space.l, paddingVertical: space.s, color: palette.danger, textAlign: 'center' },
  composer: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    gap: space.s,
    paddingHorizontal: space.m,
    paddingVertical: space.s,
    borderTopWidth: 1,
    borderColor: palette.divider,
    backgroundColor: palette.card,
  },
  input: {
    ...type.body,
    flex: 1,
    minHeight: TOUCH,
    maxHeight: 140,
    paddingHorizontal: space.l,
    paddingVertical: 11,
    borderWidth: 1,
    borderColor: palette.border,
    borderRadius: TOUCH / 2,
    backgroundColor: palette.background,
    color: palette.text,
  },
});
