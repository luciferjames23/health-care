import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import type { AppError } from '../api/errors';
import type { ChatAttachment } from '../api/types';
import { ActionButton, colors } from '../components/ui';
import { openFile } from './openFile';

export function FileButton({ file }: { file: ChatAttachment }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<AppError | null>(null);

  const open = async () => {
    setBusy(true);
    setError(null);
    setError(await openFile(file));
    setBusy(false);
  };

  return (
    <View style={styles.file}>
      <ActionButton title={`Open ${file.name}`} onPress={() => void open()} busy={busy} secondary />
      {error && <Text style={styles.error}>{error.message}</Text>}
    </View>
  );
}

const styles = StyleSheet.create({
  file: { gap: 4, marginTop: 4 },
  error: { color: colors.error },
});
