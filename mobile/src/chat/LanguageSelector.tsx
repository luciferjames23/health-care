import { useState } from 'react';
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import type { ChatLanguage } from '../api/types';
import { ActionButton, colors } from '../components/ui';
import { LANGUAGE_NAMES } from '../storage/chatLanguage';

const LANGUAGES = Object.keys(LANGUAGE_NAMES) as ChatLanguage[];

interface Props {
  language: ChatLanguage;
  onChange: (language: ChatLanguage) => void;
}

export function LanguageSelector({ language, onChange }: Props) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={`Chat language: ${LANGUAGE_NAMES[language]}`}
        hitSlop={8}
        onPress={() => setOpen(true)}
        style={styles.trigger}
      >
        <Text style={styles.triggerText}>{LANGUAGE_NAMES[language]} ▾</Text>
      </Pressable>
      <Modal visible={open} transparent animationType="fade" onRequestClose={() => setOpen(false)}>
        <View style={styles.backdrop}>
          <View style={styles.sheet}>
            <Text style={styles.title}>Chat language</Text>
            <ScrollView>
              {LANGUAGES.map((code) => (
                <Pressable
                  key={code}
                  accessibilityRole="radio"
                  accessibilityLabel={LANGUAGE_NAMES[code]}
                  accessibilityState={{ checked: code === language }}
                  onPress={() => {
                    onChange(code);
                    setOpen(false);
                  }}
                  style={[styles.option, code === language && styles.chosen]}
                >
                  <Text style={styles.name}>{LANGUAGE_NAMES[code]}</Text>
                </Pressable>
              ))}
            </ScrollView>
            <ActionButton title="Close" onPress={() => setOpen(false)} secondary />
          </View>
        </View>
      </Modal>
    </>
  );
}

const styles = StyleSheet.create({
  trigger: { alignSelf: 'flex-end', paddingHorizontal: 16, paddingVertical: 8 },
  triggerText: { color: colors.primary, fontSize: 15, fontWeight: '600' },
  backdrop: { flex: 1, justifyContent: 'center', padding: 24, backgroundColor: 'rgba(0, 0, 0, 0.4)' },
  sheet: { maxHeight: '80%', padding: 20, gap: 12, borderRadius: 12, backgroundColor: colors.card },
  title: { color: colors.text, fontSize: 18, fontWeight: '700' },
  option: { padding: 12, marginBottom: 8, borderRadius: 8, borderWidth: 1, borderColor: colors.border },
  chosen: { borderColor: colors.primary, backgroundColor: '#EFF6FF' },
  name: { color: colors.text, fontSize: 16 },
});
