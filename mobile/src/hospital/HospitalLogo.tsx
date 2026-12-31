import { useState } from 'react';
import { Image, StyleSheet } from 'react-native';

import { nameWords } from '../patients/family';
import { Avatar, IconBubble, radius } from '../ui';

interface HospitalLogoProps {
  url: string | null | undefined;
  name: string | undefined;
  size: number;
}

/** The hospital's logo, or its initial when there is none or it cannot be loaded. */
export function HospitalLogo({ url, name, size }: HospitalLogoProps) {
  const [failed, setFailed] = useState<string | null>(null);
  if (!url?.startsWith('https://') || failed === url) {
    // Only before the name is known there is no initial either.
    return name ? <Avatar name={nameWords(name)[0] ?? name} size={size} /> : <IconBubble name="medkit" size={size / 2} />;
  }
  return (
    <Image
      testID="hospital-logo"
      accessibilityIgnoresInvertColors
      source={{ uri: url }}
      resizeMode="contain"
      onError={() => setFailed(url)}
      style={[styles.logo, { width: size, height: size }]}
    />
  );
}

const styles = StyleSheet.create({ logo: { borderRadius: radius.m } });
