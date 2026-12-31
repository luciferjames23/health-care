import { Children, Fragment, type ReactNode } from 'react';
import { StyleSheet, View } from 'react-native';

import { Divider } from './Divider';
import { palette, radius, shadow } from './theme';

/** Rows that belong together, in one card with lines between them. Its ListRows are `flat`. */
export function ListGroup({ children }: { children: ReactNode }) {
  return (
    <View style={styles.group}>
      {Children.toArray(children).map((child, index) => (
        <Fragment key={index}>
          {index > 0 && <Divider />}
          {child}
        </Fragment>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({ group: { borderRadius: radius.l, backgroundColor: palette.card, ...shadow } });
