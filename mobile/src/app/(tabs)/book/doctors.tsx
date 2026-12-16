import { useLocalSearchParams, useRouter } from 'expo-router';
import { useEffect, useState } from 'react';
import { FlatList, StyleSheet, Text, TextInput, View } from 'react-native';

import type { Doctor } from '../../../api/types';
import { useGet } from '../../../api/useGet';
import { colors, LoadState, Row } from '../../../components/ui';

const SEARCH_DELAY_MS = 400;

export default function DoctorsScreen() {
  const router = useRouter();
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
      {!!departmentName && <Text style={styles.heading}>{departmentName}</Text>}
      <TextInput
        style={styles.search}
        accessibilityLabel="Search doctors"
        placeholder="Search by name or specialization"
        placeholderTextColor="#6B7280"
        autoCorrect={false}
        maxLength={100}
        value={text}
        onChangeText={setText}
      />
      <LoadState
        loading={loading}
        error={error}
        empty={!data?.length}
        emptyText={query ? 'No doctors match your search.' : 'No doctors are available in this department.'}
        onRetry={reload}
      >
        <FlatList
          data={data}
          keyExtractor={(doctor) => String(doctor.id)}
          contentContainerStyle={styles.list}
          keyboardShouldPersistTaps="handled"
          renderItem={({ item }) => (
            <Row
              title={item.name}
              subtitle={[item.specialization, item.experience_years != null && `${item.experience_years} years`]
                .filter(Boolean)
                .join(' · ')}
              onPress={() => router.push({ pathname: '/book/doctor/[id]', params: { id: String(item.id) } })}
            />
          )}
        />
      </LoadState>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, paddingHorizontal: 16, paddingTop: 16, gap: 8 },
  heading: { color: colors.text, fontSize: 18, fontWeight: '700' },
  search: {
    padding: 12,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    backgroundColor: colors.card,
    color: colors.text,
    fontSize: 16,
  },
  list: { gap: 8, paddingBottom: 16 },
});
