import type { ReactNode } from 'react';

import { space } from '../../ui/theme';

/** A text, several lines, or a status with its name in the chat's language. */
export type Cell = string | string[] | { status?: string; label?: string };

export interface TableRow {
  key: string;
  cells: Cell[];
  /** Below the cells, over the whole width. */
  footer?: string;
  buttons?: ReactNode;
}

export const FONT = 13;
export const GAP = space.s;
const COMFORT = 6; // a longer text takes more lines
const BADGE = 2 * (space.s - 2);
/** The sides of the list of messages and of the card. */
const OUTSIDE = 4 * space.l;

/** About the width of a bold letter, as a part of the font size. */
function letterWidth(letter: string): number {
  if (/\p{M}/u.test(letter)) return 0.45;
  if (/[\u0B80-\u0DFF]/.test(letter)) return 1.15; // Tamil and Malayalam
  if (/[\u0C00-\u0CFF]/.test(letter)) return 0.95; // Telugu and Kannada
  if (/[A-Zmw₹@%]/.test(letter)) return 0.75;
  return 0.56;
}
const textWidth = (text: string) => Array.from(text).reduce((sum, letter) => sum + letterWidth(letter), 0);
/** Room for the longest word, and for a short text on two lines. */
const wordWidth = (text: string) =>
  Math.max(Math.min(textWidth(text) / 2, COMFORT), ...text.split(/\s+/).map(textWidth));

function cellWidth(cell: Cell, size: number): number {
  if (typeof cell === 'string') return wordWidth(cell) * size;
  if (Array.isArray(cell)) return Math.max(...cell.map(wordWidth)) * size;
  return wordWidth(cell.label ?? '') * size + BADGE;
}

/** The width of every column, so that words are not broken; or null when they are too wide for the screen. */
export function columnWidths(header: string[], rows: TableRow[], screenWidth: number, fontScale: number): number[] | null {
  const size = FONT * fontScale;
  const needed = header.map((title, index) =>
    Math.ceil(Math.max(wordWidth(title) * size, ...rows.map(({ cells }) => cellWidth(cells[index], size)))),
  );
  const spare = screenWidth - OUTSIDE - GAP * (header.length - 1) - needed.reduce((sum, width) => sum + width, 0);
  return spare < 0 ? null : needed;
}
