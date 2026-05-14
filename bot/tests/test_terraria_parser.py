"""Tests for parse_terraria_playing.

Real Terraria 1.4.5.6 output: names first, trailer line last.
"""

from deadlock_bot.parsers.terraria import parse_terraria_playing


def test_no_players():
    assert parse_terraria_playing("No players connected.") == (0, [])


def test_no_players_no_period():
    assert parse_terraria_playing("No players connected") == (0, [])


def test_one_player():
    raw = "Dorkling (217.155.247.60:65138)\n1 player connected."
    assert parse_terraria_playing(raw) == (1, ["Dorkling"])


def test_two_players_plural():
    raw = (
        "Alice (1.2.3.4:5678)\n"
        "Bob (5.6.7.8:9012)\n"
        "2 players connected."
    )
    assert parse_terraria_playing(raw) == (2, ["Alice", "Bob"])


def test_three_players():
    raw = (
        "Alice (1.2.3.4:5678)\n"
        "Bob (5.6.7.8:9012)\n"
        "Charlie (10.0.0.1:3456)\n"
        "3 players connected."
    )
    assert parse_terraria_playing(raw) == (3, ["Alice", "Bob", "Charlie"])


def test_command_echo_filtered():
    raw = (
        ": playing\n"
        "Dorkling (217.155.247.60:65138)\n"
        "1 player connected."
    )
    assert parse_terraria_playing(raw) == (1, ["Dorkling"])


def test_name_with_spaces():
    raw = (
        "Player One (1.2.3.4:5678)\n"
        "Player Two (5.6.7.8:9012)\n"
        "2 players connected."
    )
    assert parse_terraria_playing(raw) == (2, ["Player One", "Player Two"])


def test_unparseable():
    assert parse_terraria_playing("Unknown command.") == (None, None)


def test_empty():
    assert parse_terraria_playing("") == (None, None)
