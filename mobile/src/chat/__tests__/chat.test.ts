import { columnWidths } from '../cards/columnWidths';
import { isData, plainText } from '../plainText';

test.each([
  ['**Dr. Rao** is *in* today', 'Dr. Rao is in today'],
  ['# Title\n\n\n\n* one\n- two', 'Title\n\n• one\n• two'],
  ['`APT1` and ~~old~~ _new_', 'APT1 and old new'],
  ['[Map](https://maps.example.org/a_b_c)', 'Map: https://maps.example.org/a_b_c'],
  ['**நாளை** _9:00_', 'நாளை 9:00'],
  // Not marks
  ['2 * 3 * 4 and my_file_name.pdf', '2 * 3 * 4 and my_file_name.pdf'],
  ['https://example.org/_a_/b', 'https://example.org/_a_/b'],
  ['Pain 5-6, since 2 - 3 days', 'Pain 5-6, since 2 - 3 days'],
])('plain text of %j', (text, plain) => {
  expect(plainText(text)).toBe(plain);
});

test('only whole JSON is data', () => {
  expect(isData(' {"a": 1} ')).toBe(true);
  expect(isData('[1, 2]')).toBe(true);
  for (const text of ['Hello', '[Note] take care', '{name}', '12']) expect(isData(text)).toBe(false);
});

test('a table is only used when every word fits its column', () => {
  const header = ['Date', 'Doctor', 'Status'];
  const row = (doctor: string) => [{ key: '1', cells: ['Fri 18 Dec 2026', doctor, { status: 'PAID', label: 'Paid' }] }];
  expect(columnWidths(header, row('Dr. Rao'), 360, 1)).toHaveLength(3);
  expect(columnWidths(header, row('Dr. Rao'), 360, 3)).toBeNull();
  expect(columnWidths(header, row('Dr. Venkatanarasimharajuvaripetaswamy'), 360, 1)).toBeNull();
});
