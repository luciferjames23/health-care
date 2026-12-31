import { StyleSheet, useWindowDimensions, View } from 'react-native';

import { Chip, space } from '../ui';

/** From this font scale on, one chip less is in a row. */
const LARGE = 1.3;

interface GridChip {
  key: string;
  label: string;
  chosen?: boolean;
  onPress: () => void;
}

/** Chips of the same width, in straight columns. */
export function ChipGrid({ chips, inRow, disabled }: { chips: GridChip[]; inRow: number; disabled?: boolean }) {
  const { fontScale } = useWindowDimensions();
  const columns = fontScale > LARGE ? inRow - 1 : inRow;
  return (
    <View style={styles.grid}>
      {chips.map((chip) => (
        <View key={chip.key} style={[styles.cell, { width: `${100 / columns}%` }]}>
          <Chip label={chip.label} chosen={chip.chosen} disabled={disabled} onPress={chip.onPress} fill />
        </View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  // The space between the chips is half in every cell.
  grid: { flexDirection: 'row', flexWrap: 'wrap', margin: -space.xs },
  cell: { padding: space.xs },
});
