"""Handlers — how the bot talks to game servers.

Each handler implements some subset of query_status, send_stop,
send_start. Adding a new type means a new class here, a new entry
in HandlerType (config.py), a config model, and an isinstance branch
in server.py.
"""
