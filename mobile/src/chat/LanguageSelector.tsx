import { useState } from 'react';
import { Pressable, StyleSheet, Text } from 'react-native';

import { useAccount } from '../account/AccountContext';
import { LanguagePicker } from '../components/LanguagePicker';
import { colors } from '../components/ui';
import { LANGUAGE_NAMES } from '../storage/chatLanguage';

export function LanguageSelector() {
  const { language, t } = useAccount();
  const [open, setOpen] = useState(false);
  return (
    <>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={t('chatLanguage', { language: LANGUAGE_NAMES[language] })}
        hitSlop={8}
        onPress={() => setOpen(true)}
        style={styles.trigger}
      >
        <Text style={styles.triggerText}>{LANGUAGE_NAMES[language]} ▾</Text>
      </Pressable>
      <LanguagePicker visible={open} onClose={() => setOpen(false)} />
    </>
  );
}

const styles = StyleSheet.create({
  trigger: { alignSelf: 'flex-end', paddingHorizontal: 16, paddingVertical: 8 },
  triggerText: { color: colors.primary, fontSize: 15, fontWeight: '600' },
});
