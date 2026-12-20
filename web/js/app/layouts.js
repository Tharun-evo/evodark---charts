// Multi-chart layouts. Each layout is a small text map: rows separated by "/", one letter per grid unit,
// the same letter = the same chart (a..p, in chart order). "ab/ac" = a big chart on the left, two on the right.
export const LAYOUT_ROWS = [
  [1, ['a']],
  [2, ['ab', 'a/b']],
  [3, ['abc', 'a/b/c', 'ab/ac', 'ac/bc', 'aa/bc', 'ab/cc']],
  [4, ['ab/cd', 'a/b/c/d', 'abcd', 'ab/ac/ad', 'ad/bd/cd', 'aaa/bcd', 'abc/ddd', 'ab/ac/dd', 'ab/cb/dd', 'aa/bc/bd', 'aa/bd/cd']],
  [5, ['aabbcc/dddeee', 'aaabbb/ccddee', 'abcde', 'a/b/c/d/e', 'ab/ac/ad/ae', 'ae/be/ce/de', 'aaaa/bcde', 'abcd/eeee', 'ab/cd/ee', 'aa/bc/de']],
  [6, ['abc/def', 'ab/cd/ef', 'abcdef', 'a/b/c/d/e/f', 'aab/aac/def', 'abb/acc/def']],
  [7, ['aaabbbcccddd/eeeeffffgggg', 'aaaabbbbcccc/dddeeefffggg', 'aabc/aade/aafg']],
  [8, ['abcd/efgh', 'ab/cd/ef/gh', 'aaab/aaac/aaad/efgh', 'abcdefgh']],
  [9, ['abc/def/ghi', 'aabc/aade/fghi', 'abcd/efgh/iiii', 'abcdefghi']],
  [10, ['abcde/fghij', 'ab/cd/ef/gh/ij', 'aaaa/bcde/fghi/jjjj']],
  [12, ['abcd/efgh/ijkl', 'abc/def/ghi/jkl', 'abcdef/ghijkl']],
  [14, ['abcdefg/hijklmn']],
  [16, ['abcd/efgh/ijkl/mnop', 'abcdefgh/ijklmnop']],
];
// layouts saved before the picker existed
export const LEGACY = { '1': 'a', '2h': 'ab', '2v': 'a/b', '3': 'ab/ac', '3h': 'abc', '4': 'ab/cd', '6': 'abc/def', '8': 'abcd/efgh', '12': 'abcd/efgh/ijkl' };

const _cache = new Map();
/** -> {n, cols, rows, rects:[{c, r, w, h}]} in chart order */
export function parseLayout(key) {
  key = LEGACY[key] || key;
  if (_cache.has(key)) return _cache.get(key);
  const rowsS = String(key || 'a').split('/');
  const cols = rowsS[0].length, rows = rowsS.length, box = {};
  rowsS.forEach((line, r) => [...line].forEach((ch, c) => {
    const b = box[ch] ||= { c0: c, c1: c, r0: r, r1: r };
    b.c0 = Math.min(b.c0, c); b.c1 = Math.max(b.c1, c); b.r0 = Math.min(b.r0, r); b.r1 = Math.max(b.r1, r);
  }));
  const rects = Object.keys(box).sort().map(ch => { const b = box[ch]; return { c: b.c0, r: b.r0, w: b.c1 - b.c0 + 1, h: b.r1 - b.r0 + 1 }; });
  const L = { key, n: rects.length, cols, rows, rects };
  _cache.set(key, L);
  return L;
}
export function isLayout(key) {
  key = LEGACY[key] || key;
  return LAYOUT_ROWS.some(([, v]) => v.includes(key));
}
/** small outline icon of a layout, like the picker's tiles */
export function layoutIcon(key, size = 28) {
  const L = parseLayout(key), W = 22, H = 18, x0 = 3, y0 = 5, gw = W / L.cols, gh = H / L.rows;
  const r = L.rects.map(q => `<rect x="${(x0 + q.c * gw + 0.5).toFixed(2)}" y="${(y0 + q.r * gh + 0.5).toFixed(2)}" width="${(q.w * gw - 1).toFixed(2)}" height="${(q.h * gh - 1).toFixed(2)}" rx="1"/>`).join('');
  return `<svg class="lay-ic" width="${size}" height="${size}" viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="1">${r}</svg>`;
}
