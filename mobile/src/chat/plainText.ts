/** Between the marks is a text without spaces at its ends, so "2 * 3 * 4", "my_file_name" and links stay as they are. */
const marked = (mark: string) => new RegExp(`(^|[\\s(\\["'“:;,•*_~-])${mark}(?=\\S)([^\\n]*?\\S)${mark}(?![\\p{L}\\p{N}])`, 'gu');
const MARKS = ['\\*\\*', '__', '~~', '\\*', '_', '~'].map(marked);

/** The assistant's answer without the marks of Markdown and WhatsApp, which the app would show as symbols. */
export function plainText(text: string): string {
  const plain = text
    .replace(/^[ \t]*```.*$/gm, '')
    .replace(/`([^`\n]+)`/g, '$1')
    .replace(/^[ \t]*#{1,6}[ \t]+/gm, '')
    .replace(/^[ \t]*>[ \t]+/gm, '')
    .replace(/^([ \t]*)[*-][ \t]+/gm, '$1• ')
    .replace(/!?\[([^\]\n]+)\]\((https?:[^)\s]+)\)/g, '$1: $2');
  return MARKS.reduce((result, mark) => result.replace(mark, '$1$2'), plain)
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

/** Data that was meant for a program and not for a patient. */
export function isData(text: string): boolean {
  if (!/^\s*[[{]/.test(text)) return false;
  try {
    return typeof JSON.parse(text) === 'object';
  } catch {
    return false;
  }
}
