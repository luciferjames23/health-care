import { Fragment } from 'react';
import { StyleSheet, Text, useWindowDimensions, View } from 'react-native';

import { StatusBadge } from '../../appointments/StatusBadge';
import { SummaryRow } from '../../components/CardParts';
import { Divider, palette, space, type } from '../../ui';
import { columnWidths, FONT, GAP, type Cell, type TableRow } from './columnWidths';

/** A line only breaks between the date and the time, not before "am". */
const unbroken = (lines: string[]) => lines.map((line, index) => (index ? line.replace(/ /g, '\u00A0') : line));

/** A grid. With a narrow screen, large letters or long words, every row is a list of labels and values instead. */
export function DataTable({ header, rows }: { header: string[]; rows: TableRow[] }) {
  const { width, fontScale } = useWindowDimensions();
  const widths = columnWidths(header, rows, width, fontScale);
  const column = (index: number) => ({ flexGrow: 1, flexShrink: 1, flexBasis: widths?.[index] });
  return (
    <>
      {widths && rows.length > 0 && (
        <View style={styles.cells}>
          {header.map((title, index) => (
            <Text key={index} style={[styles.title, column(index)]}>
              {title}
            </Text>
          ))}
        </View>
      )}
      {rows.map(({ key, cells, footer, buttons }) => (
        <Fragment key={key}>
          <Divider />
          <View style={styles.row}>
            {widths ? (
              <View style={styles.cells}>
                {cells.map((cell, index) => (
                  <View key={index} style={column(index)}>
                    <CellContent cell={cell} />
                  </View>
                ))}
              </View>
            ) : (
              cells.map((cell, index) =>
                typeof cell === 'string' || Array.isArray(cell) ? (
                  <SummaryRow key={index} label={header[index]} value={typeof cell === 'string' ? cell : unbroken(cell).join(' · ')} />
                ) : (
                  <StatusBadge key={index} status={cell.status} label={cell.label} />
                ),
              )
            )}
            {!!footer && <Text style={styles.footer}>{footer}</Text>}
            {buttons}
          </View>
        </Fragment>
      ))}
    </>
  );
}

function CellContent({ cell }: { cell: Cell }) {
  if (typeof cell === 'string') return <Text style={styles.text}>{cell}</Text>;
  if (Array.isArray(cell)) {
    return cell.map((line, index) => (
      <Text key={index} style={[styles.text, styles.bold]}>
        {line}
      </Text>
    ));
  }
  return <StatusBadge small status={cell.status} label={cell.label} />;
}

const styles = StyleSheet.create({
  cells: { flexDirection: 'row', alignItems: 'flex-start', gap: GAP },
  title: { color: palette.muted, fontSize: FONT, lineHeight: 18, fontWeight: '700' },
  row: { gap: space.s },
  text: { color: palette.text, fontSize: FONT, lineHeight: 18 },
  bold: { fontWeight: '700' },
  footer: { ...type.small, color: palette.muted },
});
