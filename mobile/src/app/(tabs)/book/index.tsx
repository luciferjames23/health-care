import { useRouter } from 'expo-router';
import { FlatList, StyleSheet, Text } from 'react-native';

import type { Department } from '../../../api/types';
import { useGet } from '../../../api/useGet';
import { colors, LoadState, Row } from '../../../components/ui';
import { useTranslate } from '../../../i18n/LanguageContext';

export default function DepartmentsScreen() {
  const router = useRouter();
  const t = useTranslate();
  const { data, loading, error, reload } = useGet<Department[]>('/departments');

  return (
    <LoadState
      loading={loading}
      error={error}
      empty={!data?.length}
      emptyText={t('noDepartments')}
      onRetry={reload}
    >
      <FlatList
        data={data}
        keyExtractor={(department) => String(department.id)}
        contentContainerStyle={styles.list}
        ListHeaderComponent={<Text style={styles.heading}>{t('chooseDepartment')}</Text>}
        renderItem={({ item }) => (
          <Row
            title={item.name}
            onPress={() =>
              router.push({
                pathname: '/book/doctors',
                params: { departmentId: String(item.id), departmentName: item.name },
              })
            }
          />
        )}
      />
    </LoadState>
  );
}

const styles = StyleSheet.create({
  list: { padding: 16, gap: 8 },
  heading: { color: colors.text, fontSize: 16, fontWeight: '600', marginBottom: 4 },
});
