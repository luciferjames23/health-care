import { useRouter } from 'expo-router';
import { StyleSheet, Text, View } from 'react-native';

import { useAccount } from '../../account/AccountContext';
import type { ContactCard } from '../../api/types';
import { ActionButton, colors, Detail } from '../../components/ui';
import { numberText } from '../../i18n/strings';
import { filled, openDialler, openMap, phoneNumber } from '../../hospital/contact';

/** Hospital information, the front desk or the emergency number. The buttons work on earlier cards too. */
export function ContactDetails({ card }: { card: ContactCard }) {
  const router = useRouter();
  const { t, language } = useAccount();

  const action = ({ kind, target }: ContactCard['links'][number]): (() => void) | null => {
    if (kind === 'help') return () => router.navigate('/help');
    const number = kind === 'call' ? phoneNumber(target) : null;
    if (number) return () => void openDialler(number, t);
    const url = kind === 'map' ? filled(target) : null;
    return url ? () => void openMap(url, t) : null;
  };

  return (
    <View style={[styles.card, card.emergency && styles.emergency]}>
      <Text style={[styles.title, card.emergency && styles.emergencyTitle]}>{card.title}</Text>
      {card.rows.map(({ label, value }) => !!filled(value) && <Detail key={label} label={label} value={numberText(value, language)} />)}
      {card.links.map((link, index) => {
        const onPress = action(link);
        return (
          onPress && (
            <ActionButton
              key={link.kind}
              title={link.title}
              onPress={onPress}
              secondary={index > 0 || link.kind === 'help'}
              danger={card.emergency}
            />
          )
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    gap: 10,
    padding: 14,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
  },
  emergency: { borderColor: colors.error },
  title: { color: colors.text, fontSize: 16, fontWeight: '700' },
  emergencyTitle: { color: colors.error },
});
