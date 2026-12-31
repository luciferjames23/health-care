import { useState } from 'react';
import { Image, Modal, ScrollView, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';

import { ActionButton } from '../components/ui';
import { useRtl, useTranslate } from '../i18n/LanguageContext';

const MAX_ZOOM = 4;

interface ImageViewerProps {
  uri: string;
  title: string;
  onClose: () => void;
}

/** Shows an image inside the app. Enlarged, it can be moved with a finger. */
export function ImageViewer({ uri, title, onClose }: ImageViewerProps) {
  const t = useTranslate();
  const direction = useRtl() ? 'rtl' : 'ltr';
  const { width, height } = useWindowDimensions();
  const [zoom, setZoom] = useState(1);
  const [failed, setFailed] = useState(false);
  const size = { width: width * zoom, height: height * 0.7 * zoom };

  return (
    <Modal visible animationType="fade" onRequestClose={onClose}>
      {/* A modal is a window of its own, so it needs its own provider. */}
      <SafeAreaProvider>
        <SafeAreaView style={[styles.screen, { direction }]}>
          <Text style={styles.title}>{title}</Text>
          {failed ? (
            <Text style={styles.title}>{t('imageNotShown')}</Text>
          ) : (
            <ScrollView style={styles.area}>
              <ScrollView horizontal>
                <Image
                  accessibilityLabel={title}
                  source={{ uri }}
                  resizeMode="contain"
                  style={size}
                  onError={() => setFailed(true)}
                />
              </ScrollView>
            </ScrollView>
          )}
          <View style={styles.buttons}>
            <View style={styles.button}>
              <ActionButton title={t('smaller')} onPress={() => setZoom(zoom - 1)} disabled={failed || zoom === 1} secondary />
            </View>
            <View style={styles.button}>
              <ActionButton title={t('larger')} onPress={() => setZoom(zoom + 1)} disabled={failed || zoom === MAX_ZOOM} secondary />
            </View>
            <View style={styles.button}>
              <ActionButton title={t('close')} onPress={onClose} />
            </View>
          </View>
        </SafeAreaView>
      </SafeAreaProvider>
    </Modal>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: '#000000' },
  title: { padding: 16, color: '#FFFFFF', fontSize: 16, fontWeight: '600' },
  area: { flex: 1 },
  buttons: { flexDirection: 'row', gap: 8, padding: 12 },
  button: { flex: 1 },
});
