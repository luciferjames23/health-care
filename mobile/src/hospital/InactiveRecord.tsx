import { useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { publicApi } from '../api/client';
import type { HospitalConfig } from '../api/types';
import { ActionButton, colors } from '../components/ui';
import { useLanguage } from '../i18n/LanguageContext';
import { numberText } from '../i18n/strings';
import { getSavedHospital } from '../storage/hospitalConfig';
import { openDialler, phoneNumber } from './contact';

/** Before signing in: only the front desk can help with a number whose patients are all inactive. */
export function InactiveRecord() {
  const { t, language } = useLanguage();
  const [config, setConfig] = useState<HospitalConfig | null>(null);

  useEffect(() => {
    let open = true;
    void getSavedHospital().then((saved) => {
      if (open) setConfig((loaded) => loaded ?? saved.config); // the server's answer wins
    });
    publicApi.get<HospitalConfig>('/hospital/config').then(
      ({ data }) => {
        if (open) setConfig(data);
      },
      () => {}, // the message is useful without the number too
    );
    return () => {
      open = false;
    };
  }, []);

  const desk = phoneNumber(config?.support_phone);
  return (
    <View style={styles.box}>
      <Text accessibilityLiveRegion="polite" style={styles.text}>
        {t('recordInactive')}
      </Text>
      {desk && <ActionButton title={t('callFrontDesk')} subtitle={numberText(desk, language)} onPress={() => void openDialler(desk, t)} />}
    </View>
  );
}

const styles = StyleSheet.create({
  box: { gap: 12 },
  text: { color: colors.error, fontSize: 16 },
});
