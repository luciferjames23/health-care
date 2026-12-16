import { useBottomTabBarHeight } from 'expo-router/js-tabs';
import { useState, type ReactNode } from 'react';
import { KeyboardAvoidingView, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { useAccount } from '../account/AccountContext';
import { useSingleRequest } from '../auth/useSingleRequest';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { DateField } from '../components/DateField';
import { ActionButton, colors } from '../components/ui';
import type { TextKey } from '../i18n/strings';
import { checkMember, findDuplicate, GENDERS, RELATIONSHIPS, type MemberValues } from './family';
import { usePatients } from './PatientContext';

// About the height of the status bar and title bar above this screen.
const HEADER_SPACE = 100;
const PADDING = 16;

interface Props {
  initial: MemberValues;
  /** The patient that is edited. Without it, a new one is added. */
  editedId?: number;
  /** Not for the signed-in patient. */
  withRelationship?: boolean;
  /** May return a message that the form shows instead of closing. */
  onSave: (values: MemberValues) => Promise<TextKey | void>;
  children?: ReactNode;
}

/** The details of a patient, to add or to edit. */
export function MemberForm({ initial, editedId, withRelationship = true, onSave, children }: Props) {
  const { t } = useAccount();
  const { patients } = usePatients();
  const tabBarHeight = useBottomTabBarHeight(); // with the safe area below it
  const { busy, error, run, clearError } = useSingleRequest();
  const [values, setValues] = useState(initial);
  const [checked, setChecked] = useState(false);
  const [problem, setProblem] = useState<TextKey | null>(null);
  const [confirming, setConfirming] = useState(false);

  const adding = editedId === undefined;
  // An older record can be without a relationship: that does not stop other changes.
  const errors = checkMember(values, withRelationship && (adding || !!initial.relationship));

  const change = (part: Partial<MemberValues>) => {
    setValues((old) => ({ ...old, ...part }));
    setProblem(null);
    clearError();
  };

  const send = () =>
    run(async () => {
      const message = await onSave(values);
      if (message) setProblem(message);
    });

  const save = () => {
    setChecked(true);
    clearError();
    setProblem(null);
    if (Object.keys(errors).length) return;
    if (findDuplicate(values, patients ?? [], editedId)) {
      setProblem('alreadyAdded');
      return;
    }
    const sensitive = values.dateOfBirth !== initial.dateOfBirth || values.gender !== initial.gender;
    if (!adding && sensitive) setConfirming(true);
    else void send();
  };

  const fieldError = (field: keyof MemberValues) => {
    const key = checked && errors[field];
    return key ? <Text style={styles.error}>{t(key)}</Text> : null;
  };

  const nameField = (field: 'firstName' | 'lastName', label = t(field)) => (
    <View style={styles.field}>
      <Text style={styles.label}>{label}</Text>
      <TextInput
        style={styles.input}
        accessibilityLabel={t(field)}
        autoCapitalize="words"
        autoCorrect={false}
        maxLength={50} // the server's limit
        value={values[field]}
        onChangeText={(text) => change({ [field]: text })}
        editable={!busy}
      />
      {fieldError(field)}
    </View>
  );

  return (
    <KeyboardAvoidingView style={styles.screen} behavior="padding" keyboardVerticalOffset={HEADER_SPACE}>
      <ScrollView
        testID="member-form"
        contentContainerStyle={[styles.container, { paddingBottom: PADDING + tabBarHeight }]}
        keyboardShouldPersistTaps="handled"
      >
        {children}
        {nameField('firstName')}
        {nameField('lastName', `${t('lastName')} ${t('optional')}`)}
        <View style={styles.field}>
          <Text style={styles.label}>{t('dateOfBirth')}</Text>
          <DateField
            label={t('dateOfBirth')}
            value={values.dateOfBirth}
            onChange={(dateOfBirth) => change({ dateOfBirth })}
            disabled={busy}
          />
          {fieldError('dateOfBirth')}
        </View>
        <Choice
          label={t('gender')}
          options={GENDERS}
          value={values.gender}
          onChange={(gender) => change({ gender })}
          disabled={busy}
        />
        {fieldError('gender')}
        {withRelationship && (
          <>
            <Choice
              label={t('relationship')}
              options={RELATIONSHIPS}
              value={values.relationship}
              onChange={(relationship) => change({ relationship })}
              disabled={busy}
            />
            {fieldError('relationship')}
          </>
        )}
        {(problem || error) && (
          <Text accessibilityLiveRegion="polite" style={styles.error}>
            {problem ? t(problem) : error?.message}
          </Text>
        )}
        <ActionButton title={t('save')} onPress={save} busy={busy} />
        {confirming && (
          <ConfirmDialog
            title={t('confirmChange')}
            confirmTitle={t('continue')}
            cancelTitle={t('cancel')}
            onConfirm={() => {
              setConfirming(false);
              void send();
            }}
            onClose={() => setConfirming(false)}
          />
        )}
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

interface ChoiceProps<T> {
  label: string;
  options: { value: T; label: TextKey }[];
  value: T | null;
  onChange: (value: T) => void;
  disabled: boolean;
}

function Choice<T extends string>({ label, options, value, onChange, disabled }: ChoiceProps<T>) {
  const { t } = useAccount();
  return (
    <View style={styles.field}>
      <Text style={styles.label}>{label}</Text>
      <View style={styles.options}>
        {options.map((option) => {
          const chosen = option.value === value;
          return (
            <Pressable
              key={option.value}
              accessibilityRole="radio"
              accessibilityLabel={`${label}: ${t(option.label)}`}
              accessibilityState={{ checked: chosen, disabled }}
              disabled={disabled}
              onPress={() => onChange(option.value)}
              style={[styles.option, chosen && styles.chosen]}
            >
              <Text style={[styles.optionText, chosen && styles.chosenText]}>{t(option.label)}</Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  container: { padding: PADDING, gap: 14 },
  field: { gap: 6 },
  label: { color: colors.muted },
  input: {
    padding: 14,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    backgroundColor: colors.card,
    color: colors.text,
    fontSize: 16,
  },
  options: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  option: {
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 20,
    backgroundColor: colors.card,
  },
  chosen: { borderColor: colors.primary, backgroundColor: colors.primary },
  optionText: { color: colors.text, fontSize: 15 },
  chosenText: { color: '#FFFFFF', fontWeight: '600' },
  error: { color: colors.error },
});
