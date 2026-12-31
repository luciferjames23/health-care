import { useCallback, useEffect, useRef, useState } from 'react';

import { api } from '../api/client';
import { toApiError, type AppError } from '../api/errors';
import type {
  CardTap,
  ChatAttachment,
  ChatCard,
  ChatHistoryItem,
  ChatLanguage,
  ChatMessageRequest,
  ChatReply,
  QuickReply,
} from '../api/types';
import { toChatError } from './chatError';
import type { Question } from './question';

/** What the user sends: typed text, or a tap on a quick reply or card (then `text` is its title). */
interface Outgoing {
  text: string;
  quickReplyId?: string;
  tap?: CardTap;
  /** Asked on another screen: a text that is being typed here stays. */
  elsewhere?: boolean;
}

export interface Message extends Outgoing {
  key: string;
  role: string;
  time: Date | null;
  /** Only on the user's own messages that have no answer yet. */
  status?: 'pending' | 'failed';
  error?: AppError;
  /** Not in the history: the links are only valid for a short time. */
  attachments?: ChatAttachment[];
  /** Of the history too. The server checks every tap, because the choices can be outdated. */
  cards?: ChatCard[];
}

// The assistant can take longer than the other calls.
const REPLY_TIMEOUT_MS = 60000;

/**
 * The conversation of one patient. Use it in a component with the patient's id as key, so that nothing
 * of one patient, also not a late answer, can end up with another.
 */
export function useConversation(patientId: number, language: ChatLanguage) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [quickReplies, setQuickReplies] = useState<QuickReply[]>([]);
  const [draft, setDraftState] = useState('');
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<AppError | null>(null);
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<AppError | null>(null);

  const running = useRef(false); // state alone updates too late to stop a fast double tap
  const latestDraft = useRef(''); // the draft at the time a request fails
  const lastKey = useRef(0);
  const newKey = () => `new-${++lastKey.current}`;

  const setDraft = useCallback((text: string) => {
    latestDraft.current = text;
    setDraftState(text);
  }, []);

  const load = useCallback(() => {
    running.current = true;
    return api
      .get<ChatHistoryItem[]>(`/chat/history?patient_id=${patientId}&limit=50`)
      .then(({ data }) => {
        // After a failed load there can already be messages. The answered ones are in the history now.
        setMessages((old) => [...data.map(fromHistory), ...old.filter(({ status }) => status === 'failed')]);
        setLoadError(null);
      })
      .catch((e: unknown) => setLoadError(toApiError(e)))
      .finally(() => {
        running.current = false;
        setLoading(false);
      });
  }, [patientId]);

  useEffect(() => {
    void load();
  }, [load]);

  const reload = () => {
    if (running.current) return;
    setLoading(true);
    void load();
  };

  /** `failedKey` is the failed message that this is a retry of. */
  const post = async ({ text, quickReplyId, tap, elsewhere }: Outgoing, failedKey?: string) => {
    if (running.current) return;
    const typed = !quickReplyId && !tap;
    running.current = true;
    const key = newKey();
    const offered = quickReplies;
    const sent: Message = { key, role: 'user', text, quickReplyId, tap, time: new Date(), status: 'pending' };
    setSending(true);
    setSendError(null);
    setQuickReplies([]);
    setMessages((old) => [...old.filter((message) => message.key !== failedKey), sent]);
    if (typed && !failedKey && !elsewhere) setDraft('');

    try {
      const body: ChatMessageRequest = {
        patient_id: patientId,
        ...(tap ? { action: tap } : quickReplyId ? { quick_reply_id: quickReplyId } : { text }),
        language,
      };
      const { reply } = (await api.post<ChatReply>('/chat/messages', body, { timeout: REPLY_TIMEOUT_MS })).data;
      const answer: Message = {
        key: newKey(),
        role: 'assistant',
        text: reply.text,
        time: new Date(),
        attachments: reply.attachments,
        cards: reply.cards,
      };
      setMessages((old) => [
        ...old.map((message) => (message.key === key ? { ...message, status: undefined } : message)),
        answer,
      ]);
      setQuickReplies(reply.quick_replies);
    } catch (e) {
      const error = toChatError(e);
      // Without a connection the message goes back to where it came from: the text box, the quick
      // replies or the card. Not when the box already has new text; then the message stays, with Retry.
      const takeBack =
        error.error_code === 'NETWORK_ERROR' && !failedKey && (!typed || !latestDraft.current.trim());
      if (takeBack) {
        setMessages((old) => old.filter((message) => message.key !== key));
        setQuickReplies(offered);
        if (typed) setDraft(text);
        setSendError(error);
      } else {
        setMessages((old) =>
          old.map((message) => (message.key === key ? { ...message, status: 'failed', error } : message)),
        );
      }
    } finally {
      running.current = false;
      setSending(false);
    }
  };

  return {
    messages,
    quickReplies,
    draft,
    setDraft,
    loading,
    loadError,
    reload,
    sending,
    sendError,
    sendDraft: () => {
      const text = draft.trim();
      if (text) void post({ text });
    },
    sendQuickReply: ({ id, title }: QuickReply) => void post({ text: title, quickReplyId: id }),
    ask: ({ text, quickReplyId }: Question) => void post({ text, quickReplyId, elsewhere: true }),
    /** `title` is shown as the user's message. */
    sendTap: (tap: CardTap, title: string) => void post({ text: title, tap }),
    retry: (message: Message) => void post(message, message.key),
  };
}

function fromHistory({ id, role, text, created_at, cards }: ChatHistoryItem): Message {
  // The server sends microseconds, which not every JavaScript engine can read.
  const time = created_at ? new Date(created_at.replace(/(\.\d{3})\d+/, '$1')) : null;
  return { key: `history-${id}`, role, text, time: time && !Number.isNaN(time.getTime()) ? time : null, cards };
}
