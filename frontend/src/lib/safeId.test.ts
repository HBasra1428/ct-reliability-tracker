import vectors from './safeId.test-vectors.json'
import { safeId } from './safeId'

test.each(vectors)('safeId($id)', ({ id, safe }) => expect(safeId(id)).toBe(safe))
