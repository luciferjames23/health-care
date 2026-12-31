import Ionicons from '@expo/vector-icons/Ionicons';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useEffect, useState } from 'react';
import { FlatList, StyleSheet, TextInput, View } from 'react-native';

import type { Doctor } from '../../../api/types';
import { useGet } from '../../../api/useGet';
import { LoadState } from '../../../components/ui';
import { formatAmount } from '../../../formatDate';
import { useTranslate } from '../../../i18n/LanguageContext';
import { yearsText } from '../../../patients/family';
import { Avatar, ListRow, palette, radius, SectionTitle, shadow, space, TOUCH, type } from '../../../ui';

const SEARCH_DELAY_MS = 400;

export default function DoctorsScreen() {
  const router = useRouter();
  const t = useTranslate();
  const { departmentId, departmentName } = useLocalSearchParams<{ departmentId?: string; departmentName?: string }>();
  const [text, setText] = useState('');
  const [query, setQuery] = useState('');

  // Search when the typing pauses, not on every letter.
  useEffect(() => {
    const timer = setTimeout(() => setQuery(text.trim()), SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [text]);

  const params = [
    departmentId && `department_id=${encodeURIComponent(departmentId)}`,
    query && `q=${encodeURIComponent(query)}`,
  ].filter(Boolean);
  const { data, loading, error, reload } = useGet<Doctor[]>(`/doctors${params.length ? `?${params.join('&')}` : ''}`);

  return (
    <View style={styles.screen}>
      {!!departmentName && <SectionTitle>{departmentName}</SectionTitle>}
      <View style={styles.search}>
        <Ionicons name="search" color={palette.muted} size={20} />
        <TextInput
          style={styles.input}
          accessibilityLabel={t('searchDoctors')}
          placeholder={t('searchDoctorsHint')}
          placeholderTextColor={palette.placeholder}
          autoCorrect={false}
          maxLength={100}
          value={text}
          onChangeText={setText}
        />
      </View>
      <LoadState
        loading={loading}
        skeletons={4}
        error={error}
        empty={!data?.length}
        emptyText={t(query ? 'noDoctorsFound' : 'noDoctorsInDepartment')}
        emptyIcon="search"
        onRetry={reload}
      >
        <FlatList
          data={data}
          keyExtractor={(doctor) => String(doctor.id)}
          contentContainerStyle={styles.list}
          keyboardShouldPersistTaps="handled"
          renderItem={({ item }) => (
            <ListRow
              title={item.name}
              subtitle={[
                [!departmentId && item.department, item.specialization !== item.department && item.specialization],
                [
                  item.experience_years != null && yearsText(item.experience_years, t),
                  item.consultation_fee != null && formatAmount(item.consultation_fee),
                ],
              ]
                .map((parts) => parts.filter(Boolean).join(' · '))
                .filter(Boolean)
                .join('\n')}
              leading={<Avatar name={item.name} />}
              onPress={() => router.push({ pathname: '/book/doctor/[id]', params: { id: String(item.id) } })}
            />
          )}
        />
      </LoadState>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, paddingHorizontal: space.l, paddingTop: space.m, gap: space.m },
  search: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.s,
    paddingHorizontal: space.l,
    borderRadius: radius.l,
    backgroundColor: palette.card,
    ...shadow,
  },
  input: { flex: 1, minHeight: TOUCH, paddingVertical: space.m, color: palette.text, fontSize: type.body.fontSize },
  // The sides leave room for the shadow of the cards.
  list: { gap: space.m, paddingHorizontal: 2, paddingBottom: space.xl },
});
