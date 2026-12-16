import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { useAccount } from '../account/AccountContext';
import type { ChatLanguage } from '../api/types';
import { LANGUAGE_NAMES } from '../storage/chatLanguage';
import { ActionButton, colors } from './ui';

const LANGUAGES = Object.keys(LANGUAGE_NAMES) as ChatLanguage[];

/** The list of languages, for the chat and the profile. Both change the language of the account. */
export function LanguagePicker({ visible, onClose }: { visible: boolean; onClose: () => void }) {
  const { language, setLanguage, t } = useAccount();
  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onClose}>
      <View style={styles.backdrop}>
        <View style={styles.sheet}>
          <Text style={styles.title}>{t('language')}</Text>
          <ScrollView>
            {LANGUAGES.map((code) => (
              <Pressable
                key={code}
                accessibilityRole="radio"
                accessibilityLabel={LANGUAGE_NAMES[code]}
                accessibilityState={{ checked: code === language }}
                onPress={() => {
                  if (code !== language) setLanguage(code);
                  onClose();
                }}
                style={[styles.option, code === language && styles.chosen]}
              >
                <Text style={styles.name}>{LANGUAGE_NAMES[code]}</Text>
              </Pressable>
            ))}
          </ScrollView>
          <ActionButton title={t('close')} onPress={onClose} secondary />
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'center', padding: 24, backgroundColor: 'rgba(0, 0, 0, 0.4)' },
  sheet: { maxHeight: '80%', padding: 20, gap: 12, borderRadius: 12, backgroundColor: colors.card },
  title: { color: colors.text, fontSize: 18, fontWeight: '700' },
  option: { padding: 12, marginBottom: 8, borderRadius: 8, borderWidth: 1, borderColor: colors.border },
  chosen: { borderColor: colors.primary, backgroundColor: '#EFF6FF' },
  name: { color: colors.text, fontSize: 16 },
});
