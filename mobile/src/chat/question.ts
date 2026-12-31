import { useSyncExternalStore } from 'react';

/** Something asked on another screen, which the chat sends as soon as it is open. */
export interface Question {
  /** Only sent in the conversation of this patient. */
  patientId: number;
  text: string;
  /** Sends this quick reply, with `text` as its title. */
  quickReplyId?: string;
}

// In memory and not in the address of the chat: a link from outside the app must not be able to send a message,
// and what a patient asks does not belong in an address.
let waiting: Question | null = null;
const listeners = new Set<() => void>();

function set(question: Question | null) {
  waiting = question;
  listeners.forEach((listener) => listener());
}

export const askAssistant = (question: Question) => set(question);

/** Gives the question once. */
export function takeQuestion(): Question | null {
  const question = waiting;
  if (question) set(null);
  return question;
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}

export function useWaitingQuestion(): Question | null {
  return useSyncExternalStore(subscribe, () => waiting);
}
