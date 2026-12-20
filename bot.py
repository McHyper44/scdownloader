import os
import re
import uuid
import random
import asyncio
import discord
from discord import app_commands
import yt_dlp
import imageio_ffmpeg

intents = discord.Intents.default()
intents.voice_states = True
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()
DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# Server state storage
queues: dict[int, list[dict]] = {}
now_playing: dict[int, str] = {}
volumes: dict[int, float] = {}


def make_safe_filename(title: str) -> str:
    """Убирает из названия символы, которые нельзя использовать в имени файла."""
    clean = re.sub(r'[\\/*?:"<>|]', "", title).strip()
    return clean[:100] if clean else "track"


def download_track(url: str) -> tuple[str, str]:
    """Скачивает трек с YouTube или SoundCloud и отдает в формате MP3."""
    file_id = str(uuid.uuid4())
    output_template = os.path.join(DOWNLOAD_DIR, f"{file_id}.%(ext)s")

    ydl_opts = {
        "format": "http_mp3_128/hls_mp3_128/bestaudio[ext=mp3]/bestaudio/best",
        "outtmpl": output_template,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "ffmpeg_location": FFMPEG_EXE,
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


def extract_playlist_or_track(url: str) -> list[dict]:
    """Извлекает трек, альбом или плейлист с YouTube / SoundCloud для очереди."""
    ydl_opts = {
        "extract_flat": "in_playlist",
        "quiet": True,
        "no_warnings": True,
    }
    tracks = []
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if "entries" in info:
            for entry in info["entries"]:
                if not entry:
                    continue
                track_url = entry.get("url") or entry.get("webpage_url")
                if track_url:
                    if not track_url.startswith("http"):
                        track_url = f"https://youtube.com{track_url}"
                    tracks.append({
                        "url": track_url,
                        "title": entry.get("title", "Неизвестный трек"),
                    })
        else:
            tracks.append({
                "url": info.get("webpage_url") or url,
                "title": info.get("title", "Неизвестный трек"),
            })
    return tracks


def get_stream_url(track_url: str) -> tuple[str, str]:
    """Получает прямую аудиоссылку для FFmpeg перед воспроизведением трека."""
    ydl_opts = {
        "format": "bestaudio/best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(track_url, download=False)
        return info["url"], info.get("title", "Неизвестный трек")


async def play_next_in_queue(guild: discord.Guild):
    guild_id = guild.id
    voice_client = guild.voice_client

    if not voice_client or not voice_client.is_connected():
        queues.pop(guild_id, None)
        now_playing.pop(guild_id, None)
        return

    if not queues.get(guild_id):
        now_playing.pop(guild_id, None)
        await asyncio.sleep(30)
        if (
            not queues.get(guild_id)
            and guild.voice_client
            and guild.voice_client.is_connected()
            and not guild.voice_client.is_playing()
        ):
            await guild.voice_client.disconnect(force=True)
        return

    track = queues[guild_id].pop(0)
    try:
        stream_url, title = await asyncio.to_thread(get_stream_url, track["url"])
    except Exception as e:
        print(f"Ошибка загрузки трека {track['title']}: {e}", flush=True)
        client.loop.create_task(play_next_in_queue(guild))
        return

    now_playing[guild_id] = title
    vol = volumes.get(guild_id, 0.25)

    ffmpeg_before = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
    raw_source = discord.FFmpegPCMAudio(
        stream_url,
        executable=FFMPEG_EXE,
        before_options=ffmpeg_before,
        options="-vn"
    )
    source = discord.PCMVolumeTransformer(raw_source, volume=vol)

    def after_track(err):
        if err:
            print(f"Ошибка плеера: {err}", flush=True)
        client.loop.create_task(play_next_in_queue(guild))

    voice_client.play(source, after=after_track)


@client.event
async def on_ready():
    await tree.sync()
    print(f"Бот успешно запущен как {client.user}!", flush=True)


@tree.command(name="download", description="Скачать трек с YouTube или SoundCloud в MP3")
@app_commands.describe(url="Ссылка на трек (YouTube или SoundCloud)")
async def download(interaction: discord.Interaction, url: str):
    await interaction.response.defer()

    file_path = None
    try:
        file_path, title = await asyncio.to_thread(download_track, url)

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


@tree.command(name="play", description="Включить трек, альбом или плейлист с YouTube / SoundCloud")
@app_commands.describe(url="Ссылка на трек, альбом или плейлист")
async def play(interaction: discord.Interaction, url: str):
    if not interaction.user.voice or not interaction.user.voice.channel:
        await interaction.response.send_message(
            "Сначала зайди в голосовой канал!", ephemeral=True
        )
        return

    await interaction.response.defer()
    target_channel = interaction.user.voice.channel
    guild = interaction.guild

    try:
        tracks = await asyncio.to_thread(extract_playlist_or_track, url)
    except Exception as e:
        await interaction.followup.send(f"Не удалось загрузить ссылку.\nОшибка: `{e}`")
        return

    if not tracks:
        await interaction.followup.send("Треки по этой ссылке не найдены.")
        return

    voice_client = guild.voice_client
    if voice_client is None:
        voice_client = await target_channel.connect(self_deaf=True, reconnect=True)
    elif voice_client.channel != target_channel:
        await voice_client.move_to(target_channel)

    queues.setdefault(guild.id, []).extend(tracks)

    if len(tracks) == 1:
        msg = f"Добавлен в очередь: **{tracks[0]['title']}**"
    else:
        msg = f"Добавлено треков в очередь: **{len(tracks)}** (первый: **{tracks[0]['title']}**)"

    await interaction.followup.send(msg)

    if not voice_client.is_playing() and not voice_client.is_paused():
        await play_next_in_queue(guild)


@tree.command(name="queue", description="Показать текущий трек и список очереди")
async def queue_cmd(interaction: discord.Interaction):
    guild_id = interaction.guild.id
    current = now_playing.get(guild_id)
    upcoming = queues.get(guild_id, [])

    if not current and not upcoming:
        await interaction.response.send_message("Очередь пуста.", ephemeral=True)
        return

    lines = []
    if current:
        lines.append(f"**Сейчас играет:** {current}\n")

    if upcoming:
        lines.append("**Далее в очереди:**")
        for idx, item in enumerate(upcoming[:10], start=1):
            lines.append(f"{idx}. {item['title']}")
        if len(upcoming) > 10:
            lines.append(f"*...и ещё {len(upcoming) - 10} треков*")
    else:
        lines.append("*Больше треков в очереди нет.*")

    await interaction.response.send_message("\n".join(lines))


@tree.command(name="shuffle", description="Перемешать треки в очереди")
async def shuffle(interaction: discord.Interaction):
    upcoming = queues.get(interaction.guild.id)
    if not upcoming or len(upcoming) < 2:
        await interaction.response.send_message(
            "В очереди недостаточно треков для перемешивания.", ephemeral=True
        )
        return

    random.shuffle(upcoming)
    await interaction.response.send_message(f"Очередь перемешана (**{len(upcoming)}** треков)!")


@tree.command(name="pause", description="Поставить музыку на паузу")
async def pause(interaction: discord.Interaction):
    voice_client = interaction.guild.voice_client
    if voice_client and voice_client.is_playing():
        voice_client.pause()
        await interaction.response.send_message("Пауза.")
    else:
        await interaction.response.send_message("Сейчас ничего не играет.", ephemeral=True)


@tree.command(name="resume", description="Продолжить воспроизведение")
async def resume(interaction: discord.Interaction):
    voice_client = interaction.guild.voice_client
    if voice_client and voice_client.is_paused():
        voice_client.resume()
        await interaction.response.send_message("Воспроизведение продолжено.")
    else:
        await interaction.response.send_message("Музыка не на паузе.", ephemeral=True)


@tree.command(name="volume", description="Изменить громкость бота (от 1 до 100%)")
@app_commands.describe(percent="Громкость в процентах (по умолчанию 25)")
async def volume(interaction: discord.Interaction, percent: app_commands.Range[int, 1, 100]):
    guild_id = interaction.guild.id
    new_vol = percent / 100.0
    volumes[guild_id] = new_vol

    voice_client = interaction.guild.voice_client
    if voice_client and isinstance(voice_client.source, discord.PCMVolumeTransformer):
        voice_client.source.volume = new_vol

    await interaction.response.send_message(f"Громкость установлена на **{percent}%**.")

@tree.command(name="skip", description="Пропустить текущий трек")
async def skip(interaction: discord.Interaction):
    voice_client = interaction.guild.voice_client
    if voice_client and (voice_client.is_playing() or voice_client.is_paused()):
        voice_client.stop()
        await interaction.response.send_message("Трек пропущен.")
    else:
        await interaction.response.send_message("Сейчас ничего не играет.", ephemeral=True)

@tree.command(name="stop", description="Остановить музыку, очистить очередь и выйти из канала")
async def stop(interaction: discord.Interaction):
    guild_id = interaction.guild.id
    queues.pop(guild_id, None)
    now_playing.pop(guild_id, None)

    voice_client = interaction.guild.voice_client
    if voice_client:
        voice_client.stop()
        await voice_client.disconnect(force=True)
        await interaction.response.send_message("Воспроизведение остановлено, очередь очищена.")
    elif interaction.guild.me.voice:
        await interaction.guild.change_voice_state(channel=None)
        await interaction.response.send_message("Бот отключен от голосового канала.")
    else:
        await interaction.response.send_message("Бот не в голосовом канале.", ephemeral=True)

TOKEN = os.getenv("DISCORD_TOKEN")
client.run(TOKEN)
