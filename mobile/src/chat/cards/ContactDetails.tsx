import { useRouter } from 'expo-router';
import { StyleSheet } from 'react-native';

import type { ContactCard } from '../../api/types';
import { CardHeader, SummaryRow } from '../../components/CardParts';
import { filled, openDialler, openMap, phoneNumber } from '../../hospital/contact';
import { useLanguage } from '../../i18n/LanguageContext';
import { numberText } from '../../i18n/strings';
import { Button, Card, tones, type IconName } from '../../ui';

const ICONS: Record<ContactCard['links'][number]['kind'], IconName> = {
  call: 'call',
  map: 'navigate-outline',
  help: 'information-circle-outline',
};

/** Hospital information, the front desk or the emergency number. The buttons work on earlier cards too. */
export function ContactDetails({ card }: { card: ContactCard }) {
  const router = useRouter();
  const { t, language } = useLanguage();

  const action = ({ kind, target }: ContactCard['links'][number]): (() => void) | null => {
    if (kind === 'help') return () => router.navigate('/help');
    const number = kind === 'call' ? phoneNumber(target) : null;
    if (number) return () => void openDialler(number, t);
    const url = kind === 'map' ? filled(target) : null;
    return url ? () => void openMap(url, t) : null;
  };

  return (
    <Card style={card.emergency && styles.emergency}>
      <CardHeader
        icon={card.emergency ? 'warning' : 'business-outline'}
        title={card.title}
        tone={card.emergency ? 'danger' : undefined}
      />
      {card.rows.map(({ label, value }) => !!filled(value) && <SummaryRow key={label} label={label} value={numberText(value, language)} />)}
      {card.links.map((link, index) => {
        const onPress = action(link);
        return (
          onPress && (
            <Button
              key={link.kind}
              title={link.title}
              icon={ICONS[link.kind]}
              onPress={onPress}
              variant={card.emergency ? 'danger' : index > 0 || link.kind === 'help' ? 'secondary' : 'primary'}
            />
          )
        );
      })}
    </Card>
  );
}

const styles = StyleSheet.create({
  emergency: { borderWidth: 2, borderColor: tones.danger.color, backgroundColor: '#FEF2F2' },
});
