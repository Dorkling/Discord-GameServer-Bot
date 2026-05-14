# Bot internals

## Pieces

- `config.py` — server YAMLs. Validates at startup.
- `handlers/` — talk to a game. RCON, docker_stdin, script.
- `parsers/` — pure functions, raw console output → `(count, names)`.
  Tested in `tests/`.
- `server.py` — one per YAML, owns the right handlers, exposes
  status/players/start/stop/hard_stop.
- `cog.py` — slash commands, embed rendering.
- `docker_client.py` — async wrapper around aiodocker, talks to the
  socket proxy over TCP.
- `tasks.py` — auto-shutdown loop, presence updater.
- `permissions.py` — role + admin checks.
- `__main__.py` — entry point.

The data flow for `/server status vaulthunters`:

```
slash command
  └─> ServerCog.status_cmd
      └─> Server.status()
          ├─> DockerClient.inspect("vaulthunters")     (container up?)
          └─> RconHandler.query_status("list")          (game responsive?)
              └─> minecraft_list parser                  (extract players)
      <─ ServerStatus
  <─ embed
```

The container being "running" and the game being "responsive" are
separate questions. A soft-crashed Minecraft has Docker reporting
green while RCON refuses connections we report that as
`UNRESPONSIVE`.

## Adding a server

The short version: drop a YAML in `config/servers/`, drop a compose
project in `games/`, restart the bot.

### Pick handler types

Each server has `status:` and `stop:` blocks. Each can use `rcon`,
`docker_stdin`, or `script`. `start:` defaults to `docker`.

| Game family       | status         | stop           | start  |
| ----------------- | -------------- | -------------- | ------ |
| Modded Minecraft  | `rcon`         | `rcon`         | docker |
| Vanilla Terraria  | `docker_stdin` | `docker_stdin` | docker |
| Anything else     | `script`       | `script`       | docker / script |

If your game speaks RCON, use it. More reliable than
attaching to stdin.

### What if no Linux server / no container image exists?

Write your own. Wrap the install in a small Dockerfile:

```dockerfile
FROM ubuntu:24.04
RUN apt-get update && apt-get install -y <deps>
WORKDIR /game
COPY entrypoint.sh /game/entrypoint.sh
USER 1000
ENTRYPOINT ["/game/entrypoint.sh"]
```

Mount `./data`, expose RCON to the deadlock network only,
expose the game port publicly. Keeps the security model uniform.

### Write the YAML

Drop a file at `config/servers/<n>.yml`. Filename stem must match
the `name:` field (the loader checks this).

Minimal Minecraft server:

```yaml
name: myserver
display_name: My Server
container: myserver

status:
  type: rcon
  host: myserver
  port: 25575
  password_ref: myserver_rcon
  command: list
  parser: minecraft_list

stop:
  type: rcon
  command: stop
  wait_seconds: 30

group: minecraft
features:
  whitelist: true
  auto_shutdown_idle: true
```

Then add the secret:

```yaml
# config/secrets.yml
myserver_rcon: <password>
```

Full schema is documented in `config.py`.

### Write the compose project

`games/<n>/docker-compose.yml`. Copy from an existing one and adjust:

- `container_name:` matches `container:` in the YAML and the `host:`
  in the rcon block.
- Pick a port not already in use.
- Attach to the `deadlock` network as external.
- For Minecraft, set `ENABLE_RCON: "true"` and a password matching
  `secrets.yml`. Don't publish the RCON port — bot reaches it over
  the docker bridge.
- For docker_stdin games, set `stdin_open: true` and `tty: true`.

### Bring it up

```sh
cd games/myserver
cp .env.example .env
docker compose up -d
docker compose logs -f
```

Once the game is up, allow its public port through UFW with
`ufw-docker`:

```sh
sudo ufw-docker allow myserver 25565/tcp
```

Plain `ufw allow 25565/tcp` is not enough
Then pick up the new server config:

```sh
cd ../..
docker compose restart bot
```

## Adding a new game type

If your game doesn't fit any existing handler, you're touching the code:

1. New parser under `parsers/`. Register it in `parsers/__init__.py`.
   Add tests.
2. New handler class under `handlers/`. Subclass `Handler` from
   `handlers/base.py`.
3. New pydantic model in `config.py`, add to the `StatusConfig` /
   `StopConfig` / `StartConfig` union as appropriate. New `HandlerType`
   enum value.
4. Add an isinstance branch in `server.py`'s build methods.

Cog and tasks layer don't need changes.

## Logs

JSON to stdout via structlog, picked up by Docker:

```sh
docker compose logs bot
docker compose logs bot | jq 'select(.level=="error")'
docker compose logs bot | jq 'select(.server=="vaulthunters")'
```

`LOG_LEVEL=DEBUG` in `.env` for more detail.

## Local development

```sh
cd bot
uv sync --dev
export DISCORD_TOKEN=...
export GUILD_ID=...
export DOCKER_HOST=unix:///var/run/docker.sock
uv run python -m deadlock_bot

uv run pytest -v
```