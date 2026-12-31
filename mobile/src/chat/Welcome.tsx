import { StyleSheet, Text, View } from 'react-native';

import { useTranslate } from '../i18n/LanguageContext';
import type { TextKey } from '../i18n/strings';
import { Chip, palette, space, type, type IconName } from '../ui';
import { AssistantAvatar } from './AssistantAvatar';
import type { Question } from './question';

interface Starter {
  text: TextKey;
  icon: IconName;
  /** The server's own quick reply, which works in every language. Without it the text is sent. */
  quickReply?: string;
}

const starters = (patientId: number): Starter[] => [
  { text: 'bookAnAppointment', icon: 'add-circle-outline', quickReply: 'btn_book_appt' },
  { text: 'haveFever', icon: 'thermometer-outline' },
  { text: 'myAppointments', icon: 'calendar-outline', quickReply: 'btn_my_appts' },
  { text: 'myBills', icon: 'receipt-outline', quickReply: `bl_bills_${patientId}` },
  { text: 'myRecords', icon: 'document-text-outline', quickReply: `rec_menu_${patientId}` },
  { text: 'talkToStaff', icon: 'headset-outline', quickReply: 'btn_cat_staff' },
];

/** In place of the messages, when there are none yet. */
export function Welcome({ patientId, disabled, onAsk }: { patientId: number; disabled: boolean; onAsk: (question: Question) => void }) {
  const t = useTranslate();
  return (
    <View style={styles.box}>
      <AssistantAvatar size={64} />
      <Text style={styles.text}>{t('chatWelcome')}</Text>
      <View style={styles.chips}>
        {starters(patientId).map(({ text, icon, quickReply }) => (
          <Chip
            key={text}
            icon={icon}
            label={t(text)}
            disabled={disabled}
            onPress={() => onAsk({ patientId, text: t(text), quickReplyId: quickReply })}
          />
        ))}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  box: { flexGrow: 1, alignItems: 'center', justifyContent: 'center', gap: space.l, paddingVertical: space.l },
  text: { ...type.body, width: '100%', color: palette.text, textAlign: 'center' },
  chips: { width: '100%', flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'center', gap: space.s },
});
