# Deadlock

Discord bot for managing private game servers. Runs Minecraft, Terraria,
and anything else you can put in a container.

The bot doesn't know anything about specific games. Each server is
described by a YAML file telling the bot how to ask "are you alive?"
and "how many players?", and how to start and stop you. New games are
a YAML and a compose file.

## Quick start

```bash
git clone <your-fork-url> deadlock
cd deadlock

cp .env.example .env                          # DISCORD_TOKEN, GUILD_ID
cp config/secrets.example.yml config/secrets.yml   # RCON passwords

docker compose up -d
docker compose logs -f bot
```

That gets the bot online with no game servers configured.
[bot/README.md](bot/README.md) covers adding servers.

## Layout

```
deadlock/
├── docker-compose.yml          bot + socket proxy
├── .env.example
├── bot/                        the bot
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── src/deadlock_bot/
│   ├── tests/
│   └── README.md               adding a server
├── config/
│   ├── secrets.example.yml
│   ├── secrets.yml             gitignored
│   └── servers/                one YAML per server
└── games/                      one compose project per game
```

## What's notable

- Bot runs in a container with Docker access via
  [docker-socket-proxy](https://github.com/Tecnativa/docker-socket-proxy).
  Bot can only inspect/start/stop containers.
- Status command should detect if the game is running vs the container is just hanging.
- Pluggable handlers (RCON, docker_stdin, script) so a new game would be
  a new handler class plus config.

## Requirements

- Linux host (tested on Ubuntu 24.04).
- Docker Engine 24+ + compose plugin.
- A Discord application with a bot token and the Server Members
  privileged intent enabled.

## Licence

MIT.
