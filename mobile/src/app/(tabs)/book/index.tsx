import { useRouter } from 'expo-router';
import { ScrollView, StyleSheet, View } from 'react-native';

import type { Department } from '../../../api/types';
import { useGet } from '../../../api/useGet';
import { LoadState } from '../../../components/ui';
import { useTranslate } from '../../../i18n/LanguageContext';
import { Chip, SectionTitle, space } from '../../../ui';

export default function DepartmentsScreen() {
  const router = useRouter();
  const t = useTranslate();
  const { data, loading, error, reload } = useGet<Department[]>('/departments');

  return (
    <ScrollView contentContainerStyle={styles.container}>
      <SectionTitle>{t('chooseDepartment')}</SectionTitle>
      <LoadState
        loading={loading}
        skeletons={2}
        error={error}
        empty={!data?.length}
        emptyText={t('noDepartments')}
        emptyIcon="business-outline"
        onRetry={reload}
      >
        <View style={styles.chips}>
          {data?.map(({ id, name }) => (
            <Chip
              key={id}
              icon="medkit-outline"
              label={name}
              onPress={() =>
                router.push({ pathname: '/book/doctors', params: { departmentId: String(id), departmentName: name } })
              }
            />
          ))}
        </View>
      </LoadState>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: space.l, gap: space.m },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: space.m },
});
