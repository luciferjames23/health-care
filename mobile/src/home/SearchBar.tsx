import { useState } from 'react';
import { StyleSheet, TextInput, View } from 'react-native';

import { useTranslate } from '../i18n/LanguageContext';
import { IconButton, palette, radius, shadow, space, TOUCH, type } from '../ui';

/** `onSearch` gets the text without spaces around it, never an empty one. */
export function SearchBar({ onSearch, disabled }: { onSearch: (text: string) => void; disabled: boolean }) {
  const t = useTranslate();
  const [text, setText] = useState('');
  const query = text.trim();
  const search = () => {
    if (!query || disabled) return;
    setText('');
    onSearch(query);
  };
  return (
    <View style={styles.bar}>
      <TextInput
        accessibilityLabel={t('searchHint')}
        placeholder={t('searchHint')}
        placeholderTextColor={palette.placeholder}
        // Several lines, because one line cuts the hint off when the letters are large. Enter still searches.
        multiline
        submitBehavior="blurAndSubmit"
        returnKeyType="search"
        maxLength={200}
        value={text}
        onChangeText={(next) => setText(next.replace(/\s*\n\s*/g, ' '))}
        onSubmitEditing={search}
        style={styles.input}
      />
      <IconButton icon="search" label={t('search')} onPress={search} disabled={!query || disabled} />
    </View>
  );
}

const styles = StyleSheet.create({
  bar: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingStart: space.l,
    paddingEnd: space.xs,
    borderRadius: radius.l,
    backgroundColor: palette.card,
    ...shadow,
  },
  input: { flex: 1, minHeight: TOUCH, paddingVertical: space.m, color: palette.text, fontSize: type.body.fontSize },
});
