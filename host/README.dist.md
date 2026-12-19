# The Octave device host, as ONE self-contained file.

Run `octave-pi-host.mjs` with Node.js 22+ — no install, no npm, no admin.
It lets this machine run *your* Octave sessions on *your* hardware:
it dials out to your Octave server, and runs the [pi](https://pi.dev)
agent when the server says so. Nothing is stored here except a config
file under `~/.config/octave-pi-host` (created after pairing).

## Quick start

1. In Octave: **Settings → Devices → Pair a new device** — copy the
   one-liner it shows (or just the pairing code).
2. Here:

   ```sh
   node octave-pi-host.mjs pair https://your-octave.example --code XXXXXXXX
   node octave-pi-host.mjs run
   ```

3. Back in Octave the device shows **online**; new chats run on this
   machine. `node octave-pi-host.mjs status` checks in any time.

Requirements: Node.js **22 or newer** (<https://nodejs.org>). The pi
agent is fetched automatically on first spawn (or point the host at an
existing install — see `--pi-bin` at pair time).

The authoritative sources live in the Octave repository under
`host/src`; this file is assembled from them by your Octave server at
download time, so it always matches your server's version.

License: AGPL-3.0-only.
