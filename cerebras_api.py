# !pip install cerebras-cloud-sdk

import os
from cerebras.cloud.sdk import Cerebras

import discord
from discord import app_commands
from discord.ext import commands

client = Cerebras(
    api_key=os.getenv("CEREBRAS_API_KEY")
)


def register_cerebras_api(bot: commands.Bot, guild: discord.Object) -> None:
    @bot.tree.command(name="call_cerebras", description="Set a reminder", guild=guild)
    async def call_cerebras(interaction: discord.Interaction, query: str):
        await interaction.response.send_message(_send_api_request(query))

    @bot.event
    async def on_message(query):
        if bot.user.mentioned_in(query):
            await query.channel.send(_send_api_request(query.content))

    def _send_api_request(message)->str:
        completion = client.chat.completions.create(
            messages=[{"role":"user","content":f"{message}"}],
            model="llama-3.3-70b",
            max_completion_tokens=1024,
            temperature=0.2,
            top_p=1,
            stream=False
        )
        return completion.choices[0].message.content