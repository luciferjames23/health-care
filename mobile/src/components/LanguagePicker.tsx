import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { useAccount } from '../account/AccountContext';
import type { ChatLanguage } from '../api/types';
import { LANGUAGE_NAMES } from '../storage/chatLanguage';
import { Popup } from './Popup';
import { palette, radius, space, TOUCH, type, useTheme } from '../ui';
import { ActionButton } from './ui';

const LANGUAGES = Object.keys(LANGUAGE_NAMES) as ChatLanguage[];

/** The list of languages, for the chat and the profile. Both change the language of the account. */
export function LanguagePicker({ visible, onClose }: { visible: boolean; onClose: () => void }) {
  const { language, setLanguage, t } = useAccount();
  const colors = useTheme();
  return (
    <Popup visible={visible} onClose={onClose}>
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
                style={[styles.option, code === language && { borderColor: colors.primary, backgroundColor: colors.primarySoft }]}
              >
                <Text style={styles.name}>{LANGUAGE_NAMES[code]}</Text>
              </Pressable>
            ))}
          </ScrollView>
          <ActionButton title={t('close')} onPress={onClose} secondary />
        </View>
    </Popup>
  );
}

const styles = StyleSheet.create({
  sheet: { maxHeight: '80%', padding: space.l, gap: space.m, borderRadius: radius.l, backgroundColor: palette.card },
  title: { ...type.heading, color: palette.text },
  option: {
    minHeight: TOUCH,
    justifyContent: 'center',
    padding: space.m,
    marginBottom: space.s,
    borderRadius: radius.m,
    borderWidth: 1,
    borderColor: palette.border,
  },
  name: { ...type.body, color: palette.text },
});
