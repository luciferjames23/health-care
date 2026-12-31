import { useState } from 'react';

import { Choice } from '../components/Choice';
import { DateField } from '../components/DateField';
import { useTranslate } from '../i18n/LanguageContext';
import { Field, FormField } from '../ui';
import { GENDERS, RELATIONSHIPS, type MemberErrors, type MemberValues } from './family';

interface MemberFieldsProps {
  values: MemberValues;
  errors: MemberErrors;
  /** After a try to save. Before it, a field shows its error once it was left. */
  showAll: boolean;
  onChange: (part: Partial<MemberValues>) => void;
  disabled: boolean;
  /** The server's limit. */
  maxNameLength: number;
  withRelationship?: boolean;
}

/** The details of a patient, for the registration and for family members. */
export function MemberFields({ values, errors, showAll, onChange, disabled, maxNameLength, withRelationship = false }: MemberFieldsProps) {
  const t = useTranslate();
  const [left, setLeft] = useState<Partial<Record<keyof MemberValues, boolean>>>({});
  const leave = (field: keyof MemberValues) => setLeft((old) => ({ ...old, [field]: true }));
  const errorOf = (field: keyof MemberValues) => {
    const key = (showAll || left[field]) && errors[field];
    return key ? t(key) : null;
  };

  const nameField = (field: 'firstName' | 'lastName', optional = false) => (
    <FormField
      label={t(field)}
      optional={optional}
      error={errorOf(field)}
      autoCapitalize="words"
      autoCorrect={false}
      maxLength={maxNameLength}
      value={values[field]}
      onChangeText={(text) => onChange({ [field]: text })}
      onBlur={() => leave(field)}
      editable={!disabled}
    />
  );

  return (
    <>
      {nameField('firstName')}
      {nameField('lastName', true)}
      <Field label={t('dateOfBirth')} error={errorOf('dateOfBirth')}>
        <DateField
          label={t('dateOfBirth')}
          value={values.dateOfBirth}
          onChange={(dateOfBirth) => {
            leave('dateOfBirth');
            onChange({ dateOfBirth });
          }}
          disabled={disabled}
          invalid={!!errorOf('dateOfBirth')}
        />
      </Field>
      <Choice
        label={t('gender')}
        options={GENDERS}
        value={values.gender}
        onChange={(gender) => onChange({ gender })}
        disabled={disabled}
        error={errorOf('gender')}
      />
      {withRelationship && (
        <Choice
          label={t('relationship')}
          options={RELATIONSHIPS}
          value={values.relationship}
          onChange={(relationship) => onChange({ relationship })}
          disabled={disabled}
          error={errorOf('relationship')}
        />
      )}
    </>
  );
}
