import os
import requests
import json

import discord
from discord import app_commands
from discord.ext import commands


def register_openrouter_api(bot: commands.Bot, guild: discord.Object) -> None:
    @bot.tree.command(name="call_openrouter", description="Uses the Openrouter API for an AI call", guild=guild)
    async def call_openrouter(interaction: discord.Interaction, query: str):
        response = requests.post(
        url="https://openrouter.ai/api/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {os.getenv("OPENROUTER_API_KEY")}",
            },
        data=json.dumps({
            "model": "deepseek/deepseek-r1-0528:free", # Optional
            "messages": [
            {
                "role": "user",
                "content": f"{query}"
            }
            ]
        })
        )
        data = response.json()
        content = data['choices'][0]['message']['content']
        reasoning = data['choices'][0]['message']['reasoning']
        print(data['choices'][0]['message']['content'])
        await interaction.response.send_message(content)

    # @bot.event
    # async def on_message(query):
    #     if bot.user.mentioned_in(query):
    #         await query.channel.send(_send_api_request(query.content))

    # def _send_api_request(message)->str:
    #     completion = client.chat.completions.create(
    #         messages=[{"role":"user","content":f"{message}"}],
    #         model="llama-3.3-70b",
    #         max_completion_tokens=1024,
    #         temperature=0.2,
    #         top_p=1,
    #         stream=False
    #     )
    #     return completion.choices[0].message.content