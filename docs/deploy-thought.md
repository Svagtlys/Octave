# Deploy: Octave on thought

Octave runs on **thought** (192.168.0.51, the inference box), not octave (the
ingress/docs box). Rationale:

- Inference physically runs on thought (`lemonade-server` :13305); Octave +
  its pi sessions talk to `http://192.168.0.51:13305/api/v1` — same box,
  plain HTTP, no Caddy hop, no self-signed certs anywhere.
- octave is the ingress (Caddy, paperless, authentik) on ~15 GB; a fast-
  iterating service stays off the front door.
- thought already hosts the agent infra (remote-pi-relay, mcpjungle,
  librechat). Octave joins that family.

## Memory policy (protecting the resident model)

Thought has 122 GiB unified RAM shared with the big recipes; swap is small
and OOM kills have history here. Guards:

- The container is hard-capped: `mem_limit: 3g`, `memswap_limit: 3g`
  (no swap escape). At the cap the kernel kills *Octave's* processes,
  never Lemonade's. Measured steady state incl. one live pi session:
  **~220 MiB**.
- Idle pi sessions are reaped by the supervisor after 15 min; one session
  ≈ 200–350 MiB node.
- Verify any time: `docker stats --no-stream octave-octave-1`
  and `free -h` on thought.

## Layout

- Compose: `thought:~/octave/docker-compose.yml` (name: `octave`)
- Data volume: `octave-data:/data` → SQLite DB, pi homes, pi-template,
  optional `certs/ca-bundle.crt` (unused today — inference is plain HTTP)
- Port: `8090` on thought (LAN only; no public route yet)
- Image: `octave:0.1.0` — built from this repo (see below)

## Operations

```bash
# health / status
ssh thought 'curl -s http://127.0.0.1:8090/api/health'
ssh thought 'cd ~/octave && docker compose ps'

# logs (api + spawn/set_model lines)
ssh thought 'cd ~/octave && docker compose logs --tail 50 octave'

# restart (drops live pi sessions; they respawn on next join)
ssh thought 'cd ~/octave && docker compose restart'
```

### Ship a new build (from this workstation)

```bash
cd "…/Octave-pi"
docker build -f backend/Dockerfile -t octave:0.2.0 .       # bump the tag
docker save octave:0.2.0 | gzip -1 | ssh thought 'gunzip | docker load'
ssh thought 'cd ~/octave && \
  sed -i s/octave:0.1.0/octave:0.2.0/ docker-compose.yml && \
  docker compose up -d'
curl -s http://192.168.0.51:8090/api/health
```

## Smoke test (after every deploy)

Owner account + inference config live in the volume; they survive
redeploys. If starting from an empty volume:

1. Open `http://192.168.0.51:8090` → bootstrap the owner.
2. Settings → endpoint `http://192.168.0.51:13305/api/v1`, pick a default
   model (the saved default is applied to every spawned pi via
   `set_model` — without it pi picks Lemonade catalog position 0, which
   is ACE-Step-Music, a music model).
3. Fetch models → expect ~22 with engine labels (`coder`, `vision`, …).
4. New session → send a message → streamed answer.

## Known limits / next steps

- **LAN exposure only.** If we want `octave.rhythmichome.xyz`, add a Caddy
  route on octave → `http://192.168.0.51:8090` (WS upgrade required).
- **No auth TLS yet** — cookies go over plain HTTP on the LAN; revisit if
  it ever leaves the LAN.
- Volume backup: `docker run --rm -v octave-data:/d -v $PWD:/out alpine tar
  czf /out/octave-data-$(date +%F).tgz -C /d .`
- If `~/octave` should move to `/srv/octave` (house convention), it needs
  root: `docker compose down`, `docker volume` is named so data survives,
  recreate compose at /srv and `up -d`.
