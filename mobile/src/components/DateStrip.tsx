import { useRef, type ComponentRef } from 'react';
import { Pressable, ScrollView, StyleSheet, Text } from 'react-native';

import { dateParts, formatDate } from '../formatDate';
import { useRtl, useTranslate } from '../i18n/LanguageContext';
import { palette, radius, space, type, useTheme } from '../ui';

interface DateStripProps {
  /** YYYY-MM-DD, the earliest first. */
  dates: string[];
  chosen: string | null;
  disabled?: boolean;
  onChoose: (date: string) => void;
}

/** Days in a row that scrolls to the side. */
export function DateStrip({ dates, chosen, disabled = false, onChoose }: DateStripProps) {
  const t = useTranslate();
  const rtl = useRtl();
  const { primary } = useTheme();
  const scroll = useRef<ComponentRef<typeof ScrollView>>(null);
  // Android cannot scroll sideways inside a style with another direction than the phone's. So the row is always
  // left-to-right, and for right-to-left languages it is reversed and starts at its end.
  const days = rtl ? [...dates].reverse() : dates;
  return (
    <ScrollView
      ref={scroll}
      horizontal
      showsHorizontalScrollIndicator={false}
      keyboardShouldPersistTaps="handled"
      onContentSizeChange={() => {
        if (rtl) scroll.current?.scrollToEnd({ animated: false });
      }}
      style={styles.strip}
      contentContainerStyle={styles.days}
    >
      {days.map((date) => {
        const isChosen = date === chosen;
        const color = isChosen ? palette.onPrimary : palette.text;
        const parts = dateParts(t, date);
        return (
          <Pressable
            key={date}
            accessibilityRole="button"
            accessibilityLabel={formatDate(t, date)}
            accessibilityState={{ selected: isChosen, disabled }}
            disabled={disabled}
            onPress={() => onChoose(date)}
            style={({ pressed }) => [
              styles.day,
              isChosen && { borderColor: primary, backgroundColor: primary },
              (pressed || disabled) && styles.dimmed,
            ]}
          >
            <Text style={[styles.small, { color }]}>{parts?.weekday ?? date}</Text>
            {parts && (
              <>
                <Text style={[styles.number, { color }]}>{parts.day}</Text>
                <Text style={[styles.small, { color }]}>{parts.month}</Text>
              </>
            )}
          </Pressable>
        );
      })}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  strip: { direction: 'ltr', flexGrow: 0, marginHorizontal: -space.l },
  days: { gap: space.s, paddingHorizontal: space.l },
  day: {
    minWidth: 64,
    alignItems: 'center',
    paddingVertical: space.s,
    paddingHorizontal: space.m,
    borderWidth: 1,
    borderColor: palette.border,
    borderRadius: radius.l,
    backgroundColor: palette.card,
  },
  small: { ...type.small, textAlign: 'center' },
  number: { ...type.heading, textAlign: 'center' },
  dimmed: { opacity: 0.6 },
});
