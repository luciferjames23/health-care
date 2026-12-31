import Ionicons from '@expo/vector-icons/Ionicons';
import type { ReactNode } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { errorText } from '../api/errors';
import { formatTime } from '../formatDate';
import { useTranslate } from '../i18n/LanguageContext';
import { Button, Card, palette, radius, shadow, space, type, useTheme } from '../ui';
import { AssistantAvatar, AVATAR } from './AssistantAvatar';
import { FileButton } from './FileButton';
import { isData, plainText } from './plainText';
import type { Place } from './timeline';
import type { Message } from './useConversation';

interface Props {
  message: Message;
  place: Place;
  onRetry: () => void;
  /** While another message is being sent. */
  retryDisabled: boolean;
  /** The cards of the message, over the whole width. */
  children?: ReactNode;
}

export function MessageBubble({ message, place, onRetry, retryDisabled, children }: Props) {
  const t = useTranslate();
  const { primary } = useTheme();
  const { role, time, status, error, attachments } = message;
  const own = role === 'user';
  // What the patient typed stays as it is.
  const text = own ? message.text : isData(message.text) ? t('cardNotKnown') : plainText(message.text);
  return (
    <View style={[styles.message, place.first && styles.apart]}>
      {!!text && (
        <View style={[styles.line, own && styles.ownLine]}>
          {!own && (place.first ? <AssistantAvatar staff={role === 'staff'} /> : <View style={styles.noAvatar} />)}
          <View style={[styles.bubble, own ? { backgroundColor: primary } : styles.other]}>
            {/* Selectable: a long press opens the phone's own menu to copy. */}
            <Text selectable style={[styles.text, own && styles.ownText]}>
              {text}
            </Text>
          </View>
        </View>
      )}
      {attachments?.map((file) => (
        <Card key={file.url}>
          <FileButton file={file} />
        </Card>
      ))}
      {children}
      {status === 'failed' ? (
        <View style={styles.failure}>
          <View style={styles.state}>
            <Ionicons name="alert-circle" color={palette.danger} size={18} />
            <Text style={styles.error}>{error && errorText(error, t)}</Text>
          </View>
          <Button title={t('retry')} icon="refresh" variant="text" onPress={onRetry} disabled={retryDisabled} />
        </View>
      ) : status === 'pending' ? (
        <View style={[styles.state, styles.ownState]}>
          <Text style={styles.time}>{t('sending')}</Text>
        </View>
      ) : (
        place.last &&
        time && (
          <View style={[styles.state, own ? styles.ownState : styles.otherState]}>
            <Text style={styles.time}>{formatTime(t, time)}</Text>
            {own && <Ionicons accessibilityLabel={t('sent')} name="checkmark" color={palette.muted} size={16} />}
          </View>
        )
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  message: { gap: space.xs },
  apart: { marginTop: space.s },
  line: { maxWidth: '100%', flexDirection: 'row', alignItems: 'flex-start', gap: space.s },
  ownLine: { justifyContent: 'flex-end' },
  noAvatar: { width: AVATAR },
  bubble: { flexShrink: 1, maxWidth: '80%', paddingHorizontal: space.l, paddingVertical: 10, borderRadius: radius.l },
  other: { backgroundColor: palette.card, ...shadow },
  text: { ...type.body, color: palette.text },
  ownText: { color: palette.onPrimary },
  state: { flexDirection: 'row', alignItems: 'center', gap: space.xs },
  ownState: { justifyContent: 'flex-end' },
  otherState: { marginStart: AVATAR + space.s },
  time: { ...type.small, fontSize: 12, lineHeight: 16, color: palette.muted },
  failure: { maxWidth: '80%', alignSelf: 'flex-end', alignItems: 'flex-end' },
  error: { ...type.small, flexShrink: 1, color: palette.danger },
});
