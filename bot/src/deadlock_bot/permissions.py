"""Permission checks for slash commands."""

from __future__ import annotations

import discord


class PermissionDenied(Exception):
    pass


def has_role(member: discord.Member, role_name: str) -> bool:
    return any(role.name == role_name for role in member.roles)


def check_user(interaction: discord.Interaction, role_name: str) -> None:
    member = interaction.user
    if not isinstance(member, discord.Member):
        raise PermissionDenied("this command only works in the server, not DMs")
    if not has_role(member, role_name):
        raise PermissionDenied(f"you need the `{role_name}` role")


def check_admin(interaction: discord.Interaction) -> None:
    member = interaction.user
    if not isinstance(member, discord.Member):
        raise PermissionDenied("this command only works in the server, not DMs")
    if not member.guild_permissions.administrator:
        raise PermissionDenied("this command requires Administrator permission")
