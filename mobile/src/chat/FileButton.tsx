import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import type { AppError } from '../api/errors';
import type { ChatAttachment } from '../api/types';
import { ActionButton, colors } from '../components/ui';
import { ImageViewer } from './ImageViewer';
import { deleteChatFiles, downloadFile, openFile } from './openFile';

/** Images are shown in the app, other files in the phone's viewer. */
export function FileButton({ file }: { file: ChatAttachment }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<AppError | null>(null);
  const [image, setImage] = useState<string | null>(null);

  const open = async () => {
    setBusy(true);
    setError(null);
    if (file.type.startsWith('image/')) {
      const saved = await downloadFile(file);
      setImage(saved.file?.uri ?? null);
      setError(saved.error ?? null);
    } else setError(await openFile(file));
    setBusy(false);
  };

  const close = () => {
    setImage(null);
    deleteChatFiles();
  };

  return (
    <View style={styles.file}>
      <ActionButton title={`Open ${file.name}`} onPress={() => void open()} busy={busy} secondary />
      {error && <Text style={styles.error}>{error.message}</Text>}
      {image && <ImageViewer uri={image} title={file.name} onClose={close} />}
    </View>
  );
}

const styles = StyleSheet.create({
  file: { gap: 4, marginTop: 4 },
  error: { color: colors.error },
});
