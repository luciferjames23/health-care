import { Pressable, StyleSheet, Text, View } from 'react-native';

import { errorText } from '../api/errors';
import { colors } from '../components/ui';
import { formatTime } from '../formatDate';
import { useTranslate } from '../i18n/LanguageContext';
import { useTheme } from '../ui';
import { FileButton } from './FileButton';
import type { Message } from './useConversation';

interface Props {
  message: Message;
  onRetry: () => void;
  /** While another message is being sent. */
  retryDisabled: boolean;
}

export function MessageBubble({ message, onRetry, retryDisabled }: Props) {
  const t = useTranslate();
  const { primary } = useTheme();
  const { role, text, time, status, error, attachments } = message;
  const own = role === 'user';
  return (
    <View style={[styles.message, own ? styles.right : styles.left]}>
      <View style={[styles.bubble, own ? { backgroundColor: primary } : styles.other, status && styles.unanswered]}>
        <Text selectable style={[styles.text, own && styles.ownText]}>
          {text}
        </Text>
      </View>
      {attachments?.map((file) => (
        <FileButton key={file.url} file={file} />
      ))}
      {status === 'failed' ? (
        <View style={styles.failure}>
          <Text style={styles.error}>{error && errorText(error, t)}</Text>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={t('retry')}
            accessibilityState={{ disabled: retryDisabled }}
            disabled={retryDisabled}
            hitSlop={12}
            onPress={onRetry}
          >
            <Text style={[styles.retry, { color: primary }, retryDisabled && styles.unanswered]}>{t('retry')}</Text>
          </Pressable>
        </View>
      ) : (
        <Text style={styles.time}>{status === 'pending' ? t('sending') : time && formatTime(t, time)}</Text>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  message: { maxWidth: '85%', gap: 2 },
  left: { alignSelf: 'flex-start', alignItems: 'flex-start' },
  right: { alignSelf: 'flex-end', alignItems: 'flex-end' },
  bubble: { paddingHorizontal: 14, paddingVertical: 10, borderRadius: 14 },
  other: { backgroundColor: colors.card, borderWidth: 1, borderColor: colors.border },
  unanswered: { opacity: 0.6 },
  text: { color: colors.text, fontSize: 16 },
  ownText: { color: '#FFFFFF' },
  time: { color: colors.muted, fontSize: 12 },
  failure: { alignItems: 'flex-end', gap: 4 },
  error: { color: colors.error, textAlign: 'center' },
  retry: { fontSize: 15, fontWeight: '700' },
});
