import { safeId } from './safeId.local'
test.each([['008', '008'], ['500X', '500X'], ['a b/c', 'a%20b%2Fc'], ['é', '%C3%A9'], ['1-A_b.c', '1-A_b.c']])('safeId(%s)', (i, o) => expect(safeId(i)).toBe(o))
