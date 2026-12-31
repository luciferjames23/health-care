import { useRef, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { errorText, type AppError } from '../api/errors';
import type { ChatAttachment } from '../api/types';
import { formatDay } from '../formatDate';
import { useTranslate } from '../i18n/LanguageContext';
import { Button, IconBubble, palette, space, type } from '../ui';
import { ImageViewer } from './ImageViewer';
import { deleteChatFiles, downloadFile, openPdf } from './openFile';

interface FileButtonProps {
  file: ChatAttachment;
  /** YYYY-MM-DD, part of the title of a PDF. */
  date?: string;
}

/** Images are shown in the app, PDFs in the phone's viewer. */
export function FileButton({ file, date }: FileButtonProps) {
  const t = useTranslate();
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

  const kind = file.name.startsWith('Discharge_Summary') ? 'dischargeSummary' : 'pdfDocument';
  const title = isImage ? file.name : [t(kind), date && formatDay(t, date)].filter(Boolean).join(', ');

  return (
    <View style={styles.file}>
      <View style={styles.header}>
        <IconBubble name={isImage ? 'image-outline' : 'document-text-outline'} size={20} />
        <View style={styles.titles}>
          <Text style={styles.title}>{title}</Text>
          {!isImage && <Text style={styles.name}>{file.name}</Text>}
        </View>
      </View>
      <Button
        title={t('open')}
        accessibilityLabel={t('openFile', { name: isImage ? title : `${title}, ${file.name}` })}
        icon="open-outline"
        variant="secondary"
        onPress={() => void open()}
        loading={busy}
      />
      {error && <Text style={styles.error}>{errorText(error, t)}</Text>}
      {image && <ImageViewer uri={image} title={file.name} onClose={close} />}
    </View>
  );
}

const styles = StyleSheet.create({
  file: { gap: space.m },
  header: { flexDirection: 'row', alignItems: 'center', gap: space.m },
  titles: { flex: 1 },
  title: { ...type.strong, color: palette.text },
  name: { ...type.small, color: palette.muted },
  error: { ...type.small, color: palette.danger },
});
