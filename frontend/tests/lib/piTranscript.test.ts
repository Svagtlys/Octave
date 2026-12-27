import { describe, it, expect } from 'vitest';
import { applyPiEnvelope, EMPTY_PI_TURN } from '../../src/lib/chat/piTranscript';

describe('applyPiEnvelope — thinking', () => {
  it('accumulates thinking deltas into the live block', () => {
    let s = EMPTY_PI_TURN;
    s = applyPiEnvelope(s, { t: 'thinking', data: 'hmm' });
    s = applyPiEnvelope(s, { t: 'thinking', data: '… more' });
    expect(s.thinking).toBe('hmm… more');
    expect(s.thinkingArchived).toEqual([]);
  });

  it('archives the live block at a steer boundary and starts fresh', () => {
    let s = EMPTY_PI_TURN;
    s = applyPiEnvelope(s, { t: 'thinking', data: 'before the steer' });
    s = applyPiEnvelope(s, { t: 'thinking_archive' });

    // The live block is committed to the archived list and reset…
    expect(s.thinkingArchived).toEqual(['before the steer']);
    expect(s.thinking).toBe('');

    // …so post-steer thinking renders as a NEW block after the user's row.
    s = applyPiEnvelope(s, { t: 'thinking', data: 'after the steer' });
    expect(s.thinking).toBe('after the steer');
    expect(s.thinkingArchived).toEqual(['before the steer']);
  });

  it('is a no-op when there is nothing to archive', () => {
    const s = applyPiEnvelope(EMPTY_PI_TURN, { t: 'thinking_archive' });
    expect(s.thinkingArchived).toEqual([]);
    expect(s.thinking).toBe('');
  });
});
