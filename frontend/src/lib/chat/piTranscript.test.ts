import { describe, expect, it } from 'vitest';

import { applyPiEnvelope, EMPTY_PI_TURN, type PiEnvelope } from './piTranscript';

const env = (e: PiEnvelope) => e;

describe('applyPiEnvelope', () => {
  it('accumulates delta and thinking streams', () => {
    let s = applyPiEnvelope(EMPTY_PI_TURN, env({ t: 'delta', data: 'Hello ' }));
    s = applyPiEnvelope(s, env({ t: 'delta', data: 'world' }));
    s = applyPiEnvelope(s, env({ t: 'thinking', data: 'hmm' }));
    expect(s.text).toBe('Hello world');
    expect(s.thinking).toBe('hmm');
  });

  it('tool lifecycle: start -> update -> end with details', () => {
    let s = applyPiEnvelope(
      EMPTY_PI_TURN,
      env({ t: 'tool_start', callId: 'c1', name: 'show_card', args: { title: 'T' } })
    );
    expect(s.cards).toHaveLength(1);
    expect(s.cards[0].args).toContain('title');
    s = applyPiEnvelope(s, env({ t: 'tool_update', callId: 'c1', output: 'partial' }));
    expect(s.cards[0].output).toBe('partial');
    expect(s.cards[0].done).toBe(false);
    s = applyPiEnvelope(
      s,
      env({
        t: 'tool_end',
        callId: 'c1',
        isError: false,
        output: 'final',
        details: { ui: 'octave.card/v1' },
      })
    );
    expect(s.cards[0]).toMatchObject({
      output: 'final',
      done: true,
      isError: false,
      details: { ui: 'octave.card/v1' },
    });
  });

  it('flags truncated output', () => {
    let s = applyPiEnvelope(EMPTY_PI_TURN, env({ t: 'tool_start', callId: 'c', name: 'x' }));
    s = applyPiEnvelope(
      s,
      env({ t: 'tool_end', callId: 'c', output: 'big', outputTruncated: true })
    );
    expect(s.cards[0].outputTruncated).toBe(true);
  });

  it('tool events for unknown call ids are ignored, not crashes', () => {
    const s = applyPiEnvelope(EMPTY_PI_TURN, env({ t: 'tool_end', callId: 'ghost' }));
    expect(s.cards).toHaveLength(0);
  });

  it('records and clears dialogs', () => {
    let s = applyPiEnvelope(
      EMPTY_PI_TURN,
      env({ t: 'ui_request', id: 'u1', dialog: { method: 'confirm', title: 'Ok?' } })
    );
    expect(s.dialog).toMatchObject({ id: 'u1', method: 'confirm', title: 'Ok?' });
    // settled clears the dialog (the run is over; the tool resolved elsewhere)
    s = applyPiEnvelope(s, env({ t: 'settled' }));
    expect(s.dialog).toBeNull();
  });

  it('retry notes appear and clear', () => {
    let s = applyPiEnvelope(
      EMPTY_PI_TURN,
      env({ t: 'retry', kind: 'assistant', phase: 'scheduled', attempt: 1, maxAttempts: 3 })
    );
    expect(s.retryNote).toContain('retry 1/3');
    s = applyPiEnvelope(s, env({ t: 'retry', kind: 'assistant', phase: 'ended', success: true }));
    expect(s.retryNote).toBeNull();
    s = applyPiEnvelope(
      s,
      env({ t: 'retry', kind: 'assistant', phase: 'ended', success: false, error: 'gone' })
    );
    expect(s.retryNote).toBe('gone');
  });

  it('compaction note opens and closes', () => {
    let s = applyPiEnvelope(EMPTY_PI_TURN, env({ t: 'compaction', phase: 'start' }));
    expect(s.compactionNote).toMatch(/Compacting/);
    s = applyPiEnvelope(s, env({ t: 'compaction', phase: 'end' }));
    expect(s.compactionNote).toBeNull();
  });

  it('unknown envelope tags pass state through untouched', () => {
    const s = applyPiEnvelope(EMPTY_PI_TURN, env({ t: 'brand_new' } as PiEnvelope));
    expect(s).toEqual(EMPTY_PI_TURN);
  });
});
