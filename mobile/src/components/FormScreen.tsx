import { useHeaderHeight } from 'expo-router/react-navigation';
import type { ComponentRef, ReactNode, Ref } from 'react';
import { KeyboardAvoidingView, ScrollView, StyleSheet, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { palette, space } from '../ui';

interface FormScreenProps {
  children: ReactNode;
  /** The main button. It stays at the bottom, above the keyboard. */
  footer?: ReactNode;
  /** Without a tab bar below it, the footer needs the space that the phone keeps free. */
  aboveTabs?: boolean;
  scrollRef?: Ref<ComponentRef<typeof ScrollView>>;
  testID?: string;
}

/** A form below the navigator's header. */
export function FormScreen({ children, footer, aboveTabs = true, scrollRef, testID }: FormScreenProps) {
  const headerHeight = useHeaderHeight();
  const { bottom } = useSafeAreaInsets();
  return (
    <KeyboardAvoidingView style={styles.screen} behavior="padding" keyboardVerticalOffset={headerHeight}>
      <ScrollView
        ref={scrollRef}
        testID={testID}
        style={styles.screen}
        contentContainerStyle={styles.container}
        keyboardShouldPersistTaps="handled"
      >
        {children}
      </ScrollView>
      {footer && (
        <View testID="form-footer" style={[styles.footer, !aboveTabs && { paddingBottom: space.m + bottom }]}>
          {footer}
        </View>
      )}
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: palette.background },
  container: { padding: space.l, paddingBottom: space.xl, gap: space.l },
  footer: {
    paddingVertical: space.m,
    paddingHorizontal: space.l,
    borderTopWidth: 1,
    borderColor: palette.divider,
    backgroundColor: palette.card,
  },
});
