"""Serving the pi-host device runtime straight from the repo (P6a.4).

`npx @octave/pi-host` promised a package we never published. The honest
shape for a self-hosted product is: **your Octave server is the
download source.** Two surfaces, both assembled from this repo's
``host/src`` so there is one source of truth and no build pipeline:

* ``GET /api/devices/host.mjs`` — the whole host as ONE dependency-free
  ES module (banner + ``host/src/cli.js`` + ``host/src/unzip.js``, with
  the ``ws`` import swapped for the runtime's global WebSocket). Needs
  Node 22+, runs with plain ``node`` — curl, no npm.
* compiled single-file binaries (built once by a maintainer via
  ``host/build-dist.sh``, kept out of git, served from
  ``$OCTAVE_PI_HOST_DIST`` when present) — for machines without Node.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

__all__ = [
    "BINARIES",
    "RUN_HINTS",
    "assemble_host_mjs",
    "available_binaries",
    "dist_dir",
    "host_src_dir",
]

#: filename -> human platform label; also the serve allow-list.
BINARIES = {
    "octave-pi-host-windows-x64.exe": "Windows (64-bit)",
    "octave-pi-host-linux-x64": "Linux (64-bit)",
    "octave-pi-host-darwin-arm64": "macOS (Apple Silicon)",
}

#: filename -> shell needed to make the download runnable, shown in the
#: pairing UI. Windows runs the .exe as-is; Unix needs the execute bit,
#: which no download preserves — without it the terminal answers
#: "Permission denied" and the file looks like it is "nothing".
RUN_HINTS = {
    "octave-pi-host-windows-x64.exe": "Double-click, or run in cmd: "
    "octave-pi-host-windows-x64.exe pair <server> --code <code>",
    "octave-pi-host-linux-x64": "Run: chmod +x octave-pi-host-linux-x64",
    "octave-pi-host-darwin-arm64": "Run: chmod +x octave-pi-host-darwin-arm64",
}

_UNZIP_EXPORT = re.compile(r"^export ", re.MULTILINE)
# Module-level imports move to the front of the assembled file (ESM
# requires them above any statements). unzip.js is inlined first and
# keeps its own `node:path`/`node:fs`; cli.js's overlapping set is
# hoisted and deduplicated by identifier.
_IMPORT_LINE = re.compile(r"^import\s.*?;\s*$", re.MULTILINE)


def host_src_dir() -> Path:
    """``<repo>/host/src``: env override, else this repo's layout."""
    env = os.environ.get("OCTAVE_PI_HOST_SRC")
    if env:
        return Path(env)
    # routes/hostdist.py -> routes -> octave -> src -> backend -> repo root
    return Path(__file__).resolve().parents[4] / "host" / "src"


def dist_dir() -> Path | None:
    env = os.environ.get("OCTAVE_PI_HOST_DIST")
    return Path(env) if env else None


def available_binaries() -> dict[str, str]:
    """{filename: label} for compiled binaries this server can serve."""
    dist = dist_dir()
    if dist is None or not dist.is_dir():
        return {}
    return {name: label for name, label in BINARIES.items() if (dist / name).is_file()}


def _split_imports(source: str) -> tuple[list[str], str]:
    """Return (import statements, rest-of-file)."""
    imports = _IMPORT_LINE.findall(source)
    rest = _IMPORT_LINE.sub("", source, count=len(imports))
    return imports, rest


def assemble_host_mjs() -> str:
    """cli.js + unzip.js -> one runnable file, Node >= 22, zero deps.

    String surgery on purpose: Octave ships the host source, so the
    download always matches the server. ``import { extractStoredZip }
    from './unzip.js'`` collapses to the (de-exported) module body; the
    ws import in cli.js is already a try/fallback ladder (ws package ->
    global WebSocket), and a bare module without node_modules resolves
    straight to the global.
    """
    src = host_src_dir()
    readme = src.parent / "README.dist.md"
    cli = src / "cli.js"
    unzip = src / "unzip.js"
    entry = src.parent / "bin" / "octave-pi-host.js"
    missing = [str(p) for p in (cli, unzip) if not p.is_file()]
    if missing:
        raise FileNotFoundError(
            "pi-host sources not found for single-file assembly: "
            + ", ".join(missing)
            + " (set OCTAVE_PI_HOST_SRC)"
        )
    unzip_imports, unzip_body = _split_imports(unzip.read_text(encoding="utf-8"))
    cli_source = cli.read_text(encoding="utf-8")
    cli_imports, cli_body = _split_imports(cli_source)
    # de-export: the bodies share one module scope; `export` is invalid
    # mid-file and unnecessary in a runnable entry module.
    unzip_body = _UNZIP_EXPORT.sub("", unzip_body)
    cli_body = _UNZIP_EXPORT.sub("", cli_body)
    seen: set[str] = set()
    imports: list[str] = []
    for line in unzip_imports + cli_imports:
        line = line.strip()
        if not line or line in seen:
            continue
        # unzip.js is inlined into this module; its import must vanish.
        if "./unzip.js" in line:
            continue
        seen.add(line)
        imports.append(line)
    banner = ""
    if readme.is_file():
        banner = "/*\n" + readme.read_text(encoding="utf-8").strip() + "\n*/\n"
    return (
        banner
        + "// -- bundled octave-pi-host sources (assembled at download "
        "time; do not edit) --\n"
        + "\n\n".join(imports)
        + "\n\n// begin unzip.js\n"
        + unzip_body
        + "\n// end unzip.js\n\n"
        + cli_body
        # the bin/ bootstrap: its import is already satisfied in-module.
        + "\n// -- entry (bin/octave-pi-host.js) --\n"
        + (
            re.sub(
                r"^#!.*$",
                "",
                re.sub(
                    r"^import\s.*?;\s*$",
                    "",
                    entry.read_text(encoding="utf-8"),
                    flags=re.MULTILINE,
                ),
                flags=re.MULTILINE,
            )
            if entry.is_file()
            else "\nconsole.error('missing entry bootstrap'); process.exit(1);\n"
        )
    )
