import type { Columnar } from '../data/contract'

export interface StopPoint { seq: number; stopId: string | null; schedSecs: number | null; delay: number | null; nUpdates: number; skipped: boolean; lowConf: boolean }

export function unpack(c: Columnar): StopPoint[] {
  return c.seq.map((seq, i) => ({ seq, stopId: c.stop_id[i], schedSecs: c.sched_secs[i], delay: c.delay[i], nUpdates: c.n_updates[i], skipped: c.rel[i] === 1, lowConf: c.low_conf[i] === 1 }))
}
