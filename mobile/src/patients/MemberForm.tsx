import { useState, type ReactNode } from 'react';

import { useAccount } from '../account/AccountContext';
import { errorText } from '../api/errors';
import { useSingleRequest } from '../auth/useSingleRequest';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { FormScreen } from '../components/FormScreen';
import { Notice } from '../components/Notice';
import { ActionButton } from '../components/ui';
import type { TextKey } from '../i18n/strings';
import { checkMember, findDuplicate, type MemberValues } from './family';
import { MemberFields } from './MemberFields';
import { usePatients } from './PatientContext';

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

  return (
    <FormScreen testID="member-form" footer={<ActionButton title={t('save')} onPress={save} busy={busy} />}>
      {children}
      <MemberFields
        values={values}
        errors={errors}
        showAll={checked}
        onChange={change}
        disabled={busy}
        maxNameLength={50}
        withRelationship={withRelationship}
      />
      {problem ? <Notice tone="danger" text={t(problem)} /> : error && <Notice tone="danger" text={errorText(error, t)} />}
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
    </FormScreen>
  );
}
