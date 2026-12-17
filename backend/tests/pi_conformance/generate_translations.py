#!/usr/bin/env python3
"""(Re)generate translated golden files from the pi_conformance fixtures.

    cd backend && PYTHONPATH=src python -m tests.pi_conformance.generate_translations

Run after re-recording fixtures (pi upgrade) and after intentional
translation changes; review the golden diff — it is the human gate for
"did protocol drift change what the web UI would see". CI only replays.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from octave.pi_bridge.translation import translate_event

from .contract import fixture_names, load_fixture

OUT = Path(__file__).parent.parent / "fixtures" / "pi" / "translated"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for name in fixture_names():
        records, _meta = load_fixture(name)
        lines = []
        for ev in records:
            if str(ev.get("type", "")).startswith("_"):
                continue  # recorder-synthetic: no client envelope
            translated = translate_event(ev)
            if translated is not None:
                lines.append(json.dumps(translated, sort_keys=True))
        (OUT / f"{name}.golden.jsonl").write_text(
            "".join(line + "\n" for line in lines)
        )
        print(f"{name}: {len(lines)} envelopes")
    print("review `git diff` on tests/fixtures/pi/translated/ before committing")
    return 0


if __name__ == "__main__":
    sys.exit(main())
