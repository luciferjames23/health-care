import { useEffect, useState } from 'react';
import { Animated, StyleSheet, View, type DimensionValue } from 'react-native';

import { useTranslate } from '../i18n/LanguageContext';
import { Card } from './Card';
import { palette, space } from './theme';

/** A grey bar that pulses, in the place of a text that is loading. */
export function Skeleton({ width = '100%', height = 16 }: { width?: DimensionValue; height?: number }) {
  const [opacity] = useState(() => new Animated.Value(1));
  useEffect(() => {
    const pulse = Animated.loop(
      Animated.sequence([
        Animated.timing(opacity, { toValue: 0.45, duration: 700, useNativeDriver: true }),
        Animated.timing(opacity, { toValue: 1, duration: 700, useNativeDriver: true }),
      ]),
    );
    pulse.start();
    return () => pulse.stop();
  }, [opacity]);
  return <Animated.View style={[styles.bar, { width, height, opacity }]} />;
}

/** Cards that are loading. They are read aloud once, as "Loading". */
export function SkeletonCard({ lines = 3, count = 1 }: { lines?: number; count?: number }) {
  const t = useTranslate();
  return (
    <View accessible accessibilityRole="progressbar" accessibilityLabel={t('loading')} style={styles.cards}>
      {Array.from({ length: count }, (_, card) => (
        <Card key={card}>
          {Array.from({ length: lines }, (_line, index) => (
            <Skeleton key={index} width={index === 0 ? '55%' : index === lines - 1 ? '75%' : '100%'} height={index === 0 ? 20 : 16} />
          ))}
        </Card>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  cards: { gap: space.m },
  bar: { borderRadius: space.s, backgroundColor: palette.skeleton },
});
