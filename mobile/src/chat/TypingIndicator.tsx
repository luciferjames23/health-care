import { useEffect, useState } from 'react';
import { Animated, StyleSheet, View } from 'react-native';

import { useTranslate } from '../i18n/LanguageContext';
import { palette, radius, shadow, space } from '../ui';
import { AssistantAvatar } from './AssistantAvatar';

const DOTS = [0, 1, 2];
const STEP = 180;

/** Three dots that light up one after another. Read aloud as "typing...". */
export function TypingIndicator() {
  const t = useTranslate();
  const [dots] = useState(() => DOTS.map(() => new Animated.Value(0.3)));
  useEffect(() => {
    const fade = (dot: Animated.Value, toValue: number) =>
      Animated.timing(dot, { toValue, duration: 300, useNativeDriver: true });
    const wave = Animated.loop(
      Animated.parallel(
        dots.map((dot, index) =>
          Animated.sequence([
            Animated.delay(index * STEP),
            fade(dot, 1),
            fade(dot, 0.3),
            Animated.delay((DOTS.length - index) * STEP),
          ]),
        ),
      ),
    );
    wave.start();
    return () => wave.stop();
  }, [dots]);
  return (
    <View accessible accessibilityLabel={t('typing')} accessibilityLiveRegion="polite" style={styles.row}>
      <AssistantAvatar />
      <View style={styles.bubble}>
        {dots.map((opacity, index) => (
          <Animated.View key={index} style={[styles.dot, { opacity }]} />
        ))}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'flex-start', gap: space.s },
  bubble: {
    flexDirection: 'row',
    gap: 6,
    paddingVertical: space.l,
    paddingHorizontal: space.l,
    borderRadius: radius.l,
    backgroundColor: palette.card,
    ...shadow,
  },
  dot: { width: 8, height: 8, borderRadius: 4, backgroundColor: palette.muted },
});
