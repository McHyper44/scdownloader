import os
import uuid
import asyncio
import discord
from discord import app_commands
import yt_dlp

intents = discord.Intents.default()
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)

DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)


def download_soundcloud_track(url: str) -> tuple[str, str]:
    """Скачивает трек с SoundCloud без пропусков фрагментов."""
    file_id = str(uuid.uuid4())
    output_template = os.path.join(DOWNLOAD_DIR, f"{file_id}.%(ext)s")

    ydl_opts = {
        # Сначала пробуем скачать цельный mp3-файл (http), если нет — лучший поток
        "format": "http_mp3_128/bestaudio[protocol^=http]/bestaudio[ext=mp3]/bestaudio/best",
        "outtmpl": output_template,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        # Настройки против таймаутов и «вырезов» в аудио:
        "socket_timeout": 30,               # Ждём ответ сервера до 30 сек вместо стандартных 20
        "retries": 15,                      # Повторы при обрыве соединения
        "fragment_retries": 20,             # До 20 попыток докачать каждый кусочек трека
        "skip_unavailable_fragments": False,# Запрещаем пропускать кусочки (убирает вырезы)
        "concurrent_fragment_downloads": 1, # Качаем последовательно в 1 поток, чтобы SoundCloud не резал скорость
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        title = info.get("title", "track")
        downloaded_path = ydl.prepare_filename(info)

    return downloaded_path, title


@client.event
async def on_ready():
    await tree.sync()
    print(f"Бот успешно запущен как {client.user}!")


@tree.command(name="sc", description="Скачать трек с SoundCloud по ссылке")
@app_commands.describe(url="Ссылка на трек SoundCloud")
async def sc(interaction: discord.Interaction, url: str):
    await interaction.response.defer()

    file_path = None
    try:
        file_path, title = await asyncio.to_thread(download_soundcloud_track, url)

        file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
        if file_size_mb > 10:
            await interaction.followup.send(
                f"Трек **{title}** слишком большой ({file_size_mb:.1f} МБ). Лимит Discord — 10 МБ."
            )
            return

        await interaction.followup.send(
            content=f"Готово: **{title}**",
            file=discord.File(file_path)
        )

    except Exception as e:
        await interaction.followup.send(f"Не удалось скачать трек.\nОшибка: `{e}`")

    finally:
        if file_path and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except OSError:
                pass


# Вставьте ваш токен внутрь кавычек
TOKEN = "TOKEN"
client.run(TOKEN)
