import type { Message } from './useConversation';

const SAME_GROUP = 5 * 60_000;

const sameDay = (a: Date | null, b: Date | null) => a?.toDateString() === b?.toDateString();

/** Messages of one sender, shortly after each other. */
function together(a: Message | undefined, b: Message | undefined): boolean {
  if (!a || !b || a.role !== b.role || !sameDay(a.time, b.time)) return false;
  return !a.time || !b.time || Math.abs(b.time.getTime() - a.time.getTime()) <= SAME_GROUP;
}

export interface Place {
  /** The first message of a day: the date is shown above it. */
  newDay: boolean;
  /** The avatar is shown at the first message of a group, the time below the last one. */
  first: boolean;
  last: boolean;
}

export function placeOf(messages: Message[], index: number): Place {
  const message = messages[index];
  const before = messages.slice(0, index).findLast(({ time }) => time);
  return {
    newDay: !!message.time && !sameDay(message.time, before?.time ?? null),
    first: !together(messages[index - 1], message),
    last: !together(message, messages[index + 1]),
  };
}
