"""Tests for parse_minecraft_list.

Covers the format variants real modded servers actually produce —
log prefixes, ANSI codes, slash format on Paper, etc.
"""

from deadlock_bot.parsers.minecraft import parse_minecraft_list


def test_empty_server():
    raw = "There are 0 of a max of 20 players online:"
    assert parse_minecraft_list(raw) == (0, [])


def test_one_player():
    raw = "There are 1 of a max of 20 players online: Notch"
    assert parse_minecraft_list(raw) == (1, ["Notch"])


def test_three_players():
    raw = "There are 3 of a max of 20 players online: Notch, jeb_, Dinnerbone"
    assert parse_minecraft_list(raw) == (3, ["Notch", "jeb_", "Dinnerbone"])


def test_slash_format_empty():
    raw = "There are 0/20 players online:"
    assert parse_minecraft_list(raw) == (0, [])


def test_slash_format_with_players():
    raw = "There are 2/20 players online: Alice, Bob"
    assert parse_minecraft_list(raw) == (2, ["Alice", "Bob"])


def test_log_prefix_stripped():
    raw = "[Server thread/INFO]: There are 1 of a max of 20 players online: Steve"
    assert parse_minecraft_list(raw) == (1, ["Steve"])


def test_ansi_colours_stripped():
    raw = "\x1b[32m[12:00:00] There are 1 of a max of 20 players online: Steve\x1b[0m"
    assert parse_minecraft_list(raw) == (1, ["Steve"])


def test_response_among_other_lines():
    raw = (
        "[INFO]: SomeMod did a thing\n"
        "There are 2 of a max of 20 players online: Alice, Bob\n"
        "[INFO]: more noise\n"
    )
    assert parse_minecraft_list(raw) == (2, ["Alice", "Bob"])


def test_underscore_and_numbers_in_names():
    raw = "There are 2 of a max of 20 players online: jeb_, Player_123"
    assert parse_minecraft_list(raw) == (2, ["jeb_", "Player_123"])


def test_unrecognised_response():
    raw = "Unknown command. Try /help"
    assert parse_minecraft_list(raw) == (None, None)


def test_empty_input():
    assert parse_minecraft_list("") == (None, None)
