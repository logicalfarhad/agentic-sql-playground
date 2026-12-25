import { render } from '@testing-library/react';
import { Markdown } from './markdown';

const html = (text: string) => render(<Markdown text={text} />).container;

test('bold, italic and code', () => {
  const c = html('There are **178 films** rated *G* in `film`.');
  expect(c.querySelector('strong')).toHaveTextContent('178 films');
  expect(c.querySelector('em')).toHaveTextContent('G');
  expect(c.textContent).toBe('There are 178 films rated G in film.');
});

test('SQL stars and column names stay as they are', () => {
  const text = 'COUNT(*) and SUM(*) by store_id, 3 * 4 * 5, 2*3 and 4*5';
  expect(html(text).textContent).toBe(text);
});

test('table with bold cells', () => {
  const c = html('Top films:\n\n| Film | Rentals |\n|---|---:|\n| **CAT** | 123 |\n| DEER | 112 |\n\nDone.');
  expect(c.querySelectorAll('tbody tr')).toHaveLength(2);
  expect(c.querySelector('td strong')).toHaveTextContent('CAT');
  expect(c.querySelectorAll('td')[1].style.textAlign).toBe('right');
  expect(c.textContent).not.toMatch(/[|*]/);
});

test('a long table is folded only when the result panel shows the rows', () => {
  const text = `| n |x|\n|---|---|\n${'| 1 | 2 |\n'.repeat(6)}`;
  expect(html(text).querySelector('details')).toBeNull();
  const folded = render(<Markdown text={text} foldTables />).container.querySelector('details')!;
  expect(folded.open).toBe(false);
  expect(folded.querySelectorAll('tbody tr')).toHaveLength(6);
});

test('lists keep their numbers', () => {
  const c = html('Stores:\n- **Store 1**: $5\n- Store 2\n\n3. three\n4. four');
  expect(c.querySelectorAll('ul li')).toHaveLength(2);
  expect(c.querySelector('ol')!.start).toBe(3);
});

test('HTML, links and images are never rendered', () => {
  const c = html('<img src=x onerror=alert(1)> ![a](http://evil.test/x) [b](javascript:alert(1))');
  expect(c.querySelector('img, a, script')).toBeNull();
});
