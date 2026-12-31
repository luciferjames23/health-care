import { IconBubble } from '../ui';

/** Next to the bubbles of the assistant, or of the hospital's staff. */
export const AVATAR = 32;

export function AssistantAvatar({ staff = false, size = AVATAR }: { staff?: boolean; size?: number }) {
  return <IconBubble name={staff ? 'person' : 'chatbubble-ellipses'} size={size / 2} />;
}
