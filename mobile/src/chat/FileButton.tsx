import { useRef, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import type { AppError } from '../api/errors';
import type { ChatAttachment } from '../api/types';
import { ActionButton, colors } from '../components/ui';
import { formatDay } from '../formatDate';
import { ImageViewer } from './ImageViewer';
import { deleteChatFiles, downloadFile, openPdf } from './openFile';

interface FileButtonProps {
  file: ChatAttachment;
  /** YYYY-MM-DD, part of the text on the button of a PDF. */
  date?: string;
}

/** Images are shown in the app, PDFs in the phone's viewer. */
export function FileButton({ file, date }: FileButtonProps) {
  const isImage = file.type.startsWith('image/');
  const opening = useRef(false); // `busy` only blocks the button after the next render
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<AppError | null>(null);
  const [image, setImage] = useState<string | null>(null);

  const open = async () => {
    if (opening.current) return;
    opening.current = true;
    setBusy(true);
    setError(null);
    if (isImage) {
      const saved = await downloadFile(file);
      setImage(saved.file?.uri ?? null);
      setError(saved.error ?? null);
    } else setError(await openPdf(file));
    setBusy(false);
    opening.current = false;
  };

  const close = () => {
    setImage(null);
    deleteChatFiles();
  };

  const kind = file.name.startsWith('Discharge_Summary') ? 'Discharge summary' : 'PDF document';
  const title = isImage ? `Open ${file.name}` : [kind, date && formatDay(date)].filter(Boolean).join(', ');

  return (
    <View style={styles.file}>
      <ActionButton
        title={title}
        subtitle={isImage ? undefined : file.name}
        onPress={() => void open()}
        busy={busy}
        secondary
      />
      {error && <Text style={styles.error}>{error.message}</Text>}
      {image && <ImageViewer uri={image} title={file.name} onClose={close} />}
    </View>
  );
}

const styles = StyleSheet.create({
  file: { gap: 4, marginTop: 4 },
  error: { color: colors.error },
});
