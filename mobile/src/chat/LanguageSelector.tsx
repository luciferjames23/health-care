import { useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { useAccount } from '../account/AccountContext';
import { LanguagePicker } from '../components/LanguagePicker';
import { LANGUAGE_NAMES } from '../storage/chatLanguage';
import { Chip, space } from '../ui';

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
  trigger: { alignSelf: 'flex-end', paddingHorizontal: space.l, paddingVertical: space.s },
});
