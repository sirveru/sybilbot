"""
Reminder subsystem.

This module contains everything related to the `/reminder` “GUI” and scheduling:
- UI components (dropdowns, channel picker, modal, buttons) that collect reminder details
- Persistence to database using MongoDB Atlas
- A background loop that sends reminders when due and reschedules them

`main.py` should stay small: call `register_reminders(bot, GUILD_ID)` and you're done.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
import mongodb
from bson import ObjectId

import discord
from discord import app_commands
from discord.ext import commands

reminders_collection = mongodb.db["reminders"]
print(reminders_collection)

try:
    # Python 3.9+ built-in IANA timezone support.
    # On Windows you may need `pip install tzdata` for the timezone database.
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]
    ZoneInfoNotFoundError = Exception  # type: ignore[misc,assignment]

def save_guild_data_mongodb(data: list) -> None:
    """
    Save the dict to MongoDB Atlas.
    """
    reminders_collection.insert_many(data)


def _parse_remind_time(text: str, tz_name: str) -> int:
    """
    Parse a time string into a UTC epoch seconds timestamp.

    Supported:
    - 'in 10m', 'in 2h', 'in 3d'
    - 'YYYY-MM-DD HH:MM' (treated as tz_name)
    - 'YYYY-MM-DDTHH:MM' (treated as tz_name)

    Notes:
    - We store `remind_at` in UTC seconds so it is timezone-agnostic and easy to compare.
    - Absolute date/time strings are interpreted in the selected timezone.
    """
    s = text.strip().lower()
    now = datetime.now(timezone.utc)

    if s.startswith("in "):
        rest = s[3:].strip()
        num = ""
        unit = ""
        for ch in rest:
            if ch.isdigit() and not unit:
                num += ch
            elif ch.isalpha():
                unit += ch
        if not num or not unit:
            raise ValueError("Use 'in 10m', 'in 2h', or 'in 3d'.")

        n = int(num)
        unit = unit.strip()
        if unit in {"m", "min", "mins", "minute", "minutes"}:
            dt = now + timedelta(minutes=n)
        elif unit in {"h", "hr", "hrs", "hour", "hours"}:
            dt = now + timedelta(hours=n)
        elif unit in {"d", "day", "days"}:
            dt = now + timedelta(days=n)
        else:
            raise ValueError("Unknown unit. Use m/h/d.")
        return int(dt.timestamp())

    s2 = s.replace("t", " ")
    naive = datetime.strptime(s2, "%Y-%m-%d %H:%M")

    tzinfo = timezone.utc
    if tz_name and tz_name.upper() != "UTC" and ZoneInfo is not None:
        try:
            tzinfo = ZoneInfo(tz_name)  # type: ignore[misc]
        except ZoneInfoNotFoundError:
            # If the tz isn't available in this runtime, silently fall back to UTC.
            tzinfo = timezone.utc

    dt = naive.replace(tzinfo=tzinfo)
    return int(dt.astimezone(timezone.utc).timestamp())


def _timezone_from_locale(locale: str) -> str | None:
    """
    Best-effort mapping from Discord locale to an IANA timezone.
    Discord doesn't expose a real timezone, so this is only a default guess.
    """
    if not locale:
        return None
    loc = locale.replace("_", "-")

    mapping = {
        "en-US": "America/New_York",
        "en-GB": "Europe/London",
        "en-AU": "Australia/Sydney",
        "en-NZ": "Pacific/Auckland",
        "de": "Europe/Berlin",
        "de-DE": "Europe/Berlin",
        "fr": "Europe/Paris",
        "fr-FR": "Europe/Paris",
        "es-ES": "Europe/Madrid",
        "it": "Europe/Rome",
        "it-IT": "Europe/Rome",
        "pt-BR": "America/Sao_Paulo",
        "ru": "Europe/Moscow",
        "ja": "Asia/Tokyo",
        "ko": "Asia/Seoul",
        "zh-CN": "Asia/Shanghai",
        "zh-TW": "Asia/Taipei",
        "hi": "Asia/Kolkata",
    }
    return mapping.get(loc) or mapping.get(loc.split("-")[0])


def _frequency_to_seconds(freq: str) -> int:
    """Convert a frequency key into an interval in seconds (used for rescheduling)."""
    if freq == "daily":
        return 24 * 60 * 60
    if freq == "weekly":
        return 7 * 24 * 60 * 60
    if freq == "biweekly":
        return 14 * 24 * 60 * 60
    if freq == "monthly":
        return 30 * 24 * 60 * 60  # simple approximation
    if freq == "none":
        return -1
    raise ValueError("Unknown frequency")


class FrequencySelect(discord.ui.Select):
    """
    UI dropdown for selecting reminder frequency (daily/weekly/biweekly/monthly).

    On change:
    - updates the in-memory `ReminderView.frequency`
    - updates the embed field so the user can see what they've selected
    """
    def __init__(self):
        options = [
            discord.SelectOption(label="None", description="No repeat", value="none"),
            discord.SelectOption(label="Daily", description="Repeat every day", value="daily"),
            discord.SelectOption(label="Weekly", description="Repeat every week", value="weekly"),
            discord.SelectOption(label="Biweekly", description="Repeat every two weeks", value="biweekly"),
            discord.SelectOption(label="Monthly", description="Repeat every month", value="monthly"),
        ]
        super().__init__(
            placeholder="Choose a frequency…",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        choice = self.values[0]
        label = choice.capitalize()

        view: ReminderView = self.view  # type: ignore[assignment]
        view.frequency = choice

        embed = interaction.message.embeds[0] if interaction.message and interaction.message.embeds else None
        if embed is not None:
            for idx, field in enumerate(embed.fields):
                if field.name == "Frequency":
                    embed.set_field_at(idx, name="Frequency", value=f"Selected: **{label}**", inline=False)
                    break

        await interaction.response.edit_message(content=None, embed=embed, view=view)


class ChannelPick(discord.ui.ChannelSelect):
    """
    UI channel picker for selecting where reminders should be posted.

    On change:
    - updates `ReminderView.channel_id`
    - updates the embed field with a channel mention
    """
    def __init__(self):
        super().__init__(
            placeholder="Choose a channel…",
            min_values=1,
            max_values=1,
            channel_types=[discord.ChannelType.text],
        )

    async def callback(self, interaction: discord.Interaction):
        channel = self.values[0]
        view: ReminderView = self.view  # type: ignore[assignment]
        view.channel_id = channel.id

        embed = interaction.message.embeds[0] if interaction.message and interaction.message.embeds else None
        if embed is not None:
            for idx, field in enumerate(embed.fields):
                if field.name == "Channel":
                    embed.set_field_at(idx, name="Channel", value=channel.mention, inline=False)
                    break

        await interaction.response.edit_message(content=None, embed=embed, view=view)


class ReminderDetailsModal(discord.ui.Modal, title="Reminder details"):
    """
    Modal (popup form) used to collect:
    - the time to remind (relative or absolute)
    - the reminder message text

    On submit:
    - parses the time using the currently selected timezone
    - stores it on the `ReminderView`
    - updates the embed fields to display the chosen time/message
    """
    remind_time = discord.ui.TextInput(
        label="When should I remind? (selected timezone)",
        placeholder="in 10m  OR  2026-01-28 18:30",
        required=True,
        max_length=64,
    )
    reminder_text = discord.ui.TextInput(
        label="Reminder message",
        placeholder="What should I say?",
        required=True,
        max_length=1800,
        style=discord.TextStyle.paragraph,
    )

    def __init__(self, view: "ReminderView"):
        super().__init__()
        self._view = view

    async def on_submit(self, interaction: discord.Interaction):
        try:
            tz = getattr(self._view, "timezone", "UTC") or "UTC"
            remind_at = _parse_remind_time(str(self.remind_time), tz)
        except Exception as e:
            await interaction.response.send_message(f"Couldn't parse time: {e}", ephemeral=True)
            return

        self._view.remind_at = remind_at
        self._view.message_text = str(self.reminder_text)

        embed = interaction.message.embeds[0] if interaction.message and interaction.message.embeds else None
        if embed is not None:
            when_str = f"<t:{remind_at}:F> (<t:{remind_at}:R>)"
            for idx, field in enumerate(embed.fields):
                if field.name == "Time":
                    embed.set_field_at(idx, name="Time", value=when_str, inline=False)
                elif field.name == "Message":
                    embed.set_field_at(idx, name="Message", value=self._view.message_text[:1024], inline=False)

        await interaction.response.edit_message(content=None, embed=embed, view=self._view)


class ReminderView(discord.ui.View):
    """
    Container for all reminder UI pieces (frequency dropdown, channel picker).

    The view holds the "draft reminder" state in memory while the user interacts:
    - frequency
    - channel_id
    - remind_at (UTC epoch seconds)
    - message_text

    The "Save reminder" button persists this draft into the guild JSON.
    """
    def __init__(self, default_timezone: str):
        super().__init__(timeout=180)  # seconds; set to None if you want no timeout
        self.frequency: str | None = None
        self.channel_id: int | None = None
        self.remind_at: int | None = None
        self.message_text: str | None = None
        self.timezone: str = default_timezone or "UTC"
        self.add_item(FrequencySelect())
        self.add_item(ChannelPick())

    @discord.ui.button(label="Set time + message", style=discord.ButtonStyle.primary)
    async def set_details(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ReminderDetailsModal(self))

    @discord.ui.button(label="Save reminder", style=discord.ButtonStyle.success)
    async def save_reminder(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Validation: we don't write anything until all required fields are set.
        if interaction.guild_id is None:
            await interaction.response.send_message("This can only be saved in a server.", ephemeral=True)
            return

        if self.frequency is None:
            await interaction.response.send_message("Pick a frequency first.", ephemeral=True)
            return
        if self.channel_id is None:
            await interaction.response.send_message("Pick a channel first.", ephemeral=True)
            return
        if self.remind_at is None or self.message_text is None:
            await interaction.response.send_message("Click 'Set time + message' first.", ephemeral=True)
            return

        reminders = []

        # Persist a reminder record. The scheduler loop reads these objects later.
        reminders.append(
            {
                "user_id": interaction.user.id,
                "channel_id": self.channel_id,
                "guild_id": interaction.guild_id,
                "message": self.message_text,
                "remind_at": self.remind_at,  # UTC epoch seconds
                "frequency": self.frequency,
                "timezone": self.timezone,
                "created_at": int(datetime.now(timezone.utc).timestamp()),
            }
        )
        save_guild_data_mongodb(reminders)

        embed = interaction.message.embeds[0] if interaction.message and interaction.message.embeds else None
        await interaction.response.edit_message(content="Saved reminder for this server.", embed=embed, view=None)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Cancelled", embed=None, view=None)

class DeleteReminderSelect(discord.ui.Select):
    def __init__(self, reminders: list[dict]):
        # options for the select
        options = []
        for r in reminders:
            options.append(discord.SelectOption(label=r["message"], value=str(r["_id"])))
        super().__init__(
            placeholder="Select a message to delete…",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        message_id = self.values[0]
        view: DeleteReminderView = self.view  # type: ignore[assignment]
        view.message_id = message_id

        embed = interaction.message.embeds[0] if interaction.message and interaction.message.embeds else None
        if embed is not None:
            for idx, field in enumerate(embed.fields):
                if field.name == "Reminder":
                    embed.set_field_at(idx, name="Reminder", value=message_id, inline=False)
                    break

        await interaction.response.edit_message(content=None, embed=embed, view=view)


class DeleteReminderView(discord.ui.View):
    def __init__(self, reminders: list[dict]):
        super().__init__(timeout=180)  # seconds; set to None if you want no timeout
        self.reminders = reminders
        self.message_id: str | None = None
        self.add_item(DeleteReminderSelect(reminders))

    @discord.ui.button(label="Delete", style=discord.ButtonStyle.danger)
    async def delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        reminders = self.reminders
        obj_id = ObjectId(self.message_id)
        reminders_collection.delete_one({ "_id": obj_id })
        await interaction.response.send_message(f"Reminder deleted.", ephemeral=True)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Deletion cancelled.", embed=None, view=None)

_task_started = False  # ensures we only start one background loop
_bot_ref: commands.Bot | None = None  # stored so the loop can access the bot

async def _reminder_loop_mongodb():
    assert _bot_ref is not None
    bot = _bot_ref
    await bot.wait_until_ready()
    late_grace_seconds = 30  # small tolerance so normal scheduler jitter doesn't count as "missed"
    while not bot.is_closed():
        now = int(datetime.now(timezone.utc).timestamp())

        reminders = mongodb.db["reminders"].find()
        for reminder in reminders:
            channel_id = reminder["channel_id"]
            user_id = reminder["user_id"]
            msg = reminder["message"]
            freq = reminder["frequency"]
            remind_at = reminder["remind_at"]
            new_remind_at = remind_at

            # If remind_at is greater than now (meaning the reminder is in the future),
            # skip it
            if not isinstance(remind_at, int) or remind_at > now:
                continue

            channel = bot.get_channel(channel_id)
            if channel is None:
                try:
                    channel = await bot.fetch_channel(channel_id)
                except Exception:
                    channel = None

            if channel is not None:
                try:
                    missed_count = 0
                    try:
                        interval = _frequency_to_seconds(freq)
                        lag = now - remind_at
                        if lag > late_grace_seconds:
                            # The first occurrence was missed when the bot was offline (or delayed).
                            # Count how many occurrences should have happened since `remind_at`.
                            missed_count = 1 + (lag // interval)
                            new_remind_at = remind_at + (missed_count * interval)
                        else:
                            # Normal case: reschedule to the next interval.
                            new_remind_at = remind_at + interval
                    except Exception:
                        # If frequency is invalid, delay far into future to avoid spam
                        new_remind_at = now + 365 * 24 * 60 * 60

                    if missed_count > 0:
                        await channel.send(
                            f"<@{user_id}> Reminder (missed **{missed_count}** time(s)): {msg}"
                        )
                    else:
                        await channel.send(f"<@{user_id}> Reminder: {msg}")

                    if interval == -1:
                        # Delete the reminder
                        reminders_collection.delete_one({"_id": reminder["_id"]})
                        continue
                    else:
                        # Update the reminder
                        reminders_collection.update_one({"_id": reminder["_id"]}, {"$set": {"remind_at": new_remind_at}})
                except Exception:
                    pass
        await asyncio.sleep(10)

def register_reminders(bot: commands.Bot, guild: discord.Object) -> None:
    """
    Entry point for the reminder subsystem.

    Call this once from `main.py`. It:
    - registers the `/reminder` slash command (scoped to the provided guild for faster iteration)
    - attaches an on_ready listener that starts the background scheduler loop exactly once
    """
    global _task_started, _bot_ref
    _bot_ref = bot
    if _task_started == False:
        _task_started = True
        bot.loop.create_task(_reminder_loop_mongodb())

    @bot.tree.command(name="create_reminder", description="Set a reminder", guild=guild)
    async def create_reminder(interaction: discord.Interaction):
        tz = "UTC"

        embed = discord.Embed(title="Reminder", description="Set a reminder for yourself", color=discord.Color.blue())
        embed.add_field(name="Time", value="Not set", inline=False)
        embed.add_field(name="Frequency", value="Choose using the dropdown below.", inline=False)
        embed.add_field(name="Channel", value="Not set", inline=False)
        embed.add_field(name="Timezone", value=f"**{tz}**", inline=False)
        embed.add_field(name="Message", value="Not set", inline=False)
        await interaction.response.send_message(embed=embed, view=ReminderView(default_timezone=tz), ephemeral=True)

    @bot.tree.command(name="see_reminders", description="See your reminders", guild=guild)
    async def see_reminders(interaction: discord.Interaction):
        reminders = list(mongodb.db["reminders"].find({"user_id": interaction.user.id}))

        if not reminders or len(reminders) == 0:
            await interaction.response.send_message("You have no reminders.", ephemeral=True)
            return

        embed = discord.Embed(title="Reminders", description="Your reminders", color=discord.Color.blue())
        for r in reminders:
            print(r)
            embed.add_field(name=r["message"], value=f"<t:{r['remind_at']}:F> (<t:{r['remind_at']}:R>)", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @bot.tree.command(name="delete_reminder", description="Delete a reminder", guild=guild)
    async def delete_reminder(interaction: discord.Interaction):
        reminders = list(mongodb.db["reminders"].find({"user_id": interaction.user.id}))
        if not reminders or len(reminders) == 0:
            await interaction.response.send_message("You have no reminders.", ephemeral=True)
            return

        embed = discord.Embed(title="Reminder To Delete", description="The reminder to delete", color=discord.Color.red())
        embed.add_field(name="Reminder", value="Not set", inline=False)
        
        await interaction.response.send_message(embed=embed, view=DeleteReminderView(reminders), ephemeral=True)