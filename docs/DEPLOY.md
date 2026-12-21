# Deploying Octave to `thought`

One container: FastAPI + SPA + the server-side pi harness. `thought`
(AMD Ryzen AI MAX+ 395, 122 GiB unified RAM) runs it beside Lemonade
(`https://lemonade.internal` — Caddy on `octave`, real server
`thought:13305`; see the `homelab-octave-thought` skill).

## Prerequisites

- Docker + compose plugin on `thought`.
- The Lemonade CA root (Caddy Local Authority) — without it pi's model
  discovery silently fails (`fetch failed`, no models). `compose` ships a
  named `octave-certs` volume with the bind-mount option commented in
  `docker-compose.yml` — either uncomment that line
  (`./certs/ca-bundle.crt:/data/certs/ca-bundle.crt:ro`) or drop the file
  into the volume after the first boot:

  ```sh
  # from the host that trusts Caddy (dev box):
  docker cp caddy.crt <container>:/data/certs/ca-bundle.crt
  docker compose restart   # entrypoint picks NODE_EXTRA_CA_CERTS at boot
  ```

- Decide the public port (`OCTAVE_PORT`, default 8000).

## First deploy

```sh
git clone <repo> octave && cd octave
docker compose up -d --build          # then add the CA (above) and restart
docker compose logs -f octave         # wait for "pi runtime enabled"
```

Migrations run automatically on boot. Then, in the browser:

1. **Setup** — create the owner account (first-run screen).
2. **Appendix → Inference & models** — endpoint
   `https://lemonade.internal/api/v1`, then **Fetch models** and pick
   the default from the list (typing a name is how you get `Model not
   found` / ACE-Step-Music surprises — the save response flags unknown
   defaults as `default_model_known: false`, and the UI warns).
3. Smoke: open a page, send "hello", expect a streamed reply. The
   context dock shows `working` during cold model loads (can take ~2
   min; discovery retries for ~2.5 min, so patience beats restarts).

## Updates

```sh
git pull
docker compose up -d --build
```

Volumes survive; migrations run on boot. Pi homes re-render from the
baked template on next spawn.

## Backups

Everything lives in two named volumes:

```sh
docker run --rm -v octave-data:/data -v $(pwd):/backup alpine \
  tar czf /backup/octave-data-$(date +%F).tar.gz -C /data .
```

(`octave-certs` is small; keep the CA bundle in repo-adjacent config or
re-copy it.)

## Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| Model list empty, pi log: `local-models: fetch failed` | CA missing at boot: put `ca-bundle.crt` in `/data/certs` (volume or bind mount) and **restart** — the entrypoint exports `NODE_EXTRA_CA_CERTS` only when the file exists at boot. |
| Chat answers come from the wrong model | Default id doesn't exist on the engine — pi falls back to the first listed. Re-pick via **Fetch models**; check the save warning. |
| `set_model(...) failed after N attempts` | Engine booting or wrong id. Boot: wait. Wrong id: see above. |
| Transcript looks empty mid-turn in the REST API | Expected in pi mode: events ingest at idle; the live WS UI is authoritative during a turn. |
| Port clash on 8000 | `OCTAVE_PORT=8080 docker compose up -d`. |
| Need shell inside | `docker exec -it octave-... sh` (user `octave`; pi homes at `/data/pihomes`). |

## Verification checklist (the E2E we run)

Setup → login → save inference (expect `default_model_known: true`) →
create notebook → new page → send a prompt → assistant reply streams in
the page. See `docs/UI-ROADMAP.md` for the UI's own checks.
