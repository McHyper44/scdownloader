import os
import re
import uuid
import asyncio
import discord
from discord import app_commands
import yt_dlp
import imageio_ffmpeg

intents = discord.Intents.default()
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)

DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)


def make_safe_filename(title: str) -> str:
    """Убирает из названия символы, которые нельзя использовать в имени файла."""
    clean = re.sub(r'[\\/*?:"<>|]', "", title).strip()
    return clean[:100] if clean else "track"


def download_soundcloud_track(url: str) -> tuple[str, str]:
    """Скачивает трек с SoundCloud и гарантированно отдает в формате MP3."""
    file_id = str(uuid.uuid4())
    output_template = os.path.join(DOWNLOAD_DIR, f"{file_id}.%(ext)s")

    ydl_opts = {
        "format": "http_mp3_128/hls_mp3_128/bestaudio[ext=mp3]/bestaudio/best",
        "outtmpl": output_template,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "ffmpeg_location": imageio_ffmpeg.get_ffmpeg_exe(),
        "socket_timeout": 30,
        "retries": 15,
        "fragment_retries": 20,
        "skip_unavailable_fragments": False,
        "concurrent_fragment_downloads": 1,
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }],
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        title = info.get("title", "track")
        downloaded_path = os.path.join(DOWNLOAD_DIR, f"{file_id}.mp3")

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

        safe_name = make_safe_filename(title)
        await interaction.followup.send(
            content=f"Готово: **{title}**",
            file=discord.File(file_path, filename=f"{safe_name}.mp3")
        )

    except Exception as e:
        await interaction.followup.send(f"Не удалось скачать трек.\nОшибка: `{e}`")

    finally:
        if file_path and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except OSError:
                pass


TOKEN = os.getenv("DISCORD_TOKEN")
client.run(TOKEN)
