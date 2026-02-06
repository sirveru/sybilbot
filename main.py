import discord
from discord.ext import commands
import logging
from dotenv import load_dotenv
import os

load_dotenv()

import reminders
import cerebras_api
import openrouter_api
import mongodb

token = os.getenv("DISCORD_TOKEN")

handler = logging.FileHandler(filename="discord.log", encoding="utf-8", mode="w")
intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents)

GUILD_ID = discord.Object(id=515242297969868801)

@bot.event
async def on_ready():
    print(f"Logged in as {bot.user}")
    print(f"Bot is in {len(bot.guilds)} server(s).")

    mongodb.ping_mongodb()
    print(mongodb.db)

    for guild in bot.guilds:
        try:
            guild = discord.Object(id=guild.id)
            reminders.register_reminders(bot, guild)
            cerebras_api.register_cerebras_api(bot, guild)
            openrouter_api.register_openrouter_api(bot, guild)
            synced = await bot.tree.sync(guild=guild)
            print(f'Synced {len(synced)} commands to {guild.id}')
        except Exception as e:
            print(f"Error syncing commands: {e}")
            continue

@bot.event
async def on_message(message):
    if message.author == bot.user:
        return
    await bot.process_commands(message)

@bot.tree.command(name="ping", description="Ping the bot", guild=GUILD_ID)
async def ping(interaction: discord.Interaction):
    await interaction.response.send_message("Pong!")

bot.run(token, log_handler=handler, log_level=logging.DEBUG)