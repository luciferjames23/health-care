import { useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { useAccount } from '../account/AccountContext';
import { LanguagePicker } from '../components/LanguagePicker';
import { LANGUAGE_NAMES } from '../storage/chatLanguage';
import { Chip } from '../ui';

export function LanguageSelector() {
  const { language, t } = useAccount();
  const [open, setOpen] = useState(false);
  return (
    <>
      <View style={styles.trigger}>
        <Chip
          icon="language-outline"
          label={LANGUAGE_NAMES[language]}
          accessibilityLabel={t('chatLanguage', { language: LANGUAGE_NAMES[language] })}
          onPress={() => setOpen(true)}
          opensList
          compact
        />
      </View>
      <LanguagePicker visible={open} onClose={() => setOpen(false)} />
    </>
  );
}

const styles = StyleSheet.create({
  // The name of the patient gives way.
  trigger: { flexShrink: 0, maxWidth: '100%' },
});
