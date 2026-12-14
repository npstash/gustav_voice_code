"""The Discord bot: the front end of the voice client in Discord.

The bot connects Discord to the API of voice_client: the voice channel, the text channel, the
command channel and the log channel. It ends each utterance with the segmenter of voice_client
or at the end of the Discord frames of the speaker. It holds no function of the voice client.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import TYPE_CHECKING

from gustaw_agent_broker_client import LogEvent
from gustaw_voice_code_voice_client import config as cfg
from gustaw_voice_code_voice_client import gitinfo, logs, settings, tls
from gustaw_voice_code_voice_client.client import LISTENING, VoiceClient, prepare
from gustaw_voice_code_voice_client.credentials import CredentialStore, Credentials
from gustaw_voice_code_voice_client.outputs import Delivery, Output, OutputChannel, OutputKind
from gustaw_voice_code_voice_client.pcm import Pcm
from gustaw_voice_code_voice_client.segmenter import Utterance

from . import settings as bot_settings
from .logchannel import ChannelLogHandler, pack
from .menus import CommandChannel

if TYPE_CHECKING:   # the Discord and audio libraries load when the bot starts
    from discord import Member, Message, VoiceChannel, VoiceClient as DiscordVoice, VoiceState

    from .audio import Downmixer

log_watchdog = logs.get("watchdog")
log_capture = logs.get("voice_capture")
log_feedback = logs.get("feedback")
log_server = logs.get("server_client")

RESTART = 3
HOURGLASS = "\N{HOURGLASS WITH FLOWING SAND}"
THUMBS_UP = "\N{THUMBS UP SIGN}"


class TextOutput:
    """The output channel ``text``: the spoken commands, the replies and the notices go into the text channel.

    A spoken command is a quote block, so that the commands and the replies are easy to tell apart.
    """

    id = "text"
    default_gap_s = 0.0

    def __init__(self, post: Callable[[str], Awaitable[None]]):
        self._post = post

    def accepts(self, output: Output) -> bool:
        return output.kind in (OutputKind.REPLY, OutputKind.NOTICE, OutputKind.INPUT, OutputKind.KIT_REPLY) \
            and bool(output.text.strip())

    async def prepare(self, output: Output) -> Delivery:
        if output.kind is OutputKind.INPUT:
            quote = "\n".join(f"> {line}" for line in output.text.splitlines())
            return lambda: self._post(quote)
        return lambda: self._post(output.text)


class VoiceBot:
    """The Discord front end. ``self.voice`` is the voice client."""

    def __init__(self, conf: cfg.ConfigFile, creds: Credentials, store: CredentialStore):
        import aiohttp
        import discord

        from . import audio

        self.discord = discord
        self.audio = audio
        self.conf = conf
        self.creds = creds
        self.store = store
        self.text_output = TextOutput(self._post_text)
        self.voice = VoiceClient(conf, creds, store, self, bot_settings.applies_at_restart,
                                 user=bot_settings.user(conf=conf))
        self.values = self.voice.values
        self.exit_code = 0
        self._restart_pending = False
        self.channel_log = ChannelLogHandler()
        self.menu = CommandChannel(conf, self.voice.agents, settings.COMPONENTS, self._bot_status, self.restart,
                                   bot_settings.applies_at_restart, bot_settings.check)
        self._downmixers: dict[str, Downmixer] = {}
        self._hourglass: set[int] = set()    # the IDs of the typed messages that show the hourglass
        self._reaction_lock = asyncio.Lock()
        self._vc: DiscordVoice | None = None
        self._voice_lock = asyncio.Lock()
        self._tasks: list[asyncio.Task[None]] = []
        self._ready = False

        intents = discord.Intents.default()
        intents.message_content = True
        intents.voice_states = True
        # Discord REST and both gateways use this connector: the certificate check of the OS.
        self.bot = discord.Bot(intents=intents, connector=aiohttp.TCPConnector(ssl=tls.public_context()))
        self.bot.add_listener(self._on_ready, "on_ready")
        self.bot.add_listener(self._on_message, "on_message")
        self.bot.add_listener(self._on_voice_state_update, "on_voice_state_update")

    @property
    def state(self) -> str:
        return self.voice.state

    def restart(self) -> None:
        """Restart bot: end with exit code 3. Docker starts the container again (restart policy unless-stopped).

        The bot closes only after it sent the reply of the command channel (_on_message).
        """
        self.exit_code = RESTART
        self._restart_pending = True

    async def _close_for_restart(self) -> None:
        log_watchdog.info("Restart of the bot")
        await self.channel_log.flush_once()
        await self.bot.close()

    # --- the front end of the voice client -------------------------------------------------

    async def play(self, parts: AsyncIterator[Pcm]) -> None:
        """Play the speech or a sound of the voice client in the voice channel: one stream for each output."""
        vc = self._vc
        if vc is None or not vc.is_connected():
            return
        from .capture import StreamSource

        done: asyncio.Future[Exception | None] = asyncio.get_running_loop().create_future()

        def after(error: Exception | None) -> None:
            if not done.done():
                done.get_loop().call_soon_threadsafe(done.set_result, error)

        while vc.is_playing():
            await asyncio.sleep(0.05)
        source = StreamSource()
        upmixer = self.audio.Upmixer()
        started = False
        try:
            async for pcm in parts:
                source.write(upmixer.feed(pcm))
                if not started:
                    vc.play(source, after=after)
                    started = True
            source.write(upmixer.flush())
        finally:
            source.close()
        if not started:
            return
        error = await done
        if error:
            log_feedback.warning("Playback error: %s", error)
        if source.underruns:
            log_feedback.info("Playback waited for speech: %d ms of silence", source.underruns * 20)

    def output_channels(self) -> list[OutputChannel]:
        """The text channel. The replies and the notices go there also when the bot is not in the voice channel."""
        return [self.text_output]

    def on_state(self, state: str) -> None:
        """The state of the voice client changed. The bot shows no state."""

    def on_agent_log(self, event: LogEvent) -> None:
        """A log line of an agent: to the log channel only, not to the log file of the bot.

        The component of the line is the name of the agent.
        """
        level = event.level.value
        record = logging.makeLogRecord({
            "name": "voice_code.server", "levelno": logs.level_number(level),
            "levelname": level, "msg": f"{event.component}: {event.message}"})
        record.component = event.agent
        self.channel_log.emit(record)

    async def _post_text(self, text: str) -> None:
        """Write a reply or a notice into the text channel."""
        try:
            channel = await self._channel("discord.text_channel_id")
            if channel is None:
                return
            for part in pack(text.splitlines()):
                await channel.send(part, allowed_mentions=self.discord.AllowedMentions.none())
        except Exception as exc:  # noqa: BLE001 - the log has the reply or the notice
            log_server.warning("The text was not written to the text channel: %s", exc)

    # --- audio input -----------------------------------------------------------------------

    def on_audio(self, user_id: int, pcm: bytes, now: float) -> None:
        """One packet from Pycord, in the event loop."""
        if not bot_settings.user_allowed(self.values.get_list("discord.allowed_user_ids"), user_id):
            return
        speaker = str(user_id)
        if speaker not in self._downmixers:
            self._downmixers[speaker] = self.audio.Downmixer()
        mono = self._downmixers[speaker].feed(pcm)
        if self.voice.state == LISTENING:
            utterance = self.voice.segmenter(speaker).feed(mono, now)
            if utterance is not None:
                self._end(speaker, utterance)
        else:
            self.voice.speech_while_working(speaker, mono)

    def _end(self, speaker: str, utterance: Utterance) -> None:
        """End an utterance: sound 2, then the utterance goes to the voice client."""
        if self.voice.state != LISTENING:
            return
        asyncio.get_running_loop().create_task(self.voice.end_sound())
        self.voice.utterance(speaker, utterance)

    async def _segment_timer(self) -> None:
        """End an utterance when Discord sends no more frames of the speaker."""
        while True:
            await asyncio.sleep(0.05)
            if self.voice.state != LISTENING:
                continue
            now = time.monotonic()
            for speaker, segmenter in self.voice.segmenters().items():
                utterance = segmenter.check(now)
                if utterance is not None:
                    self._end(speaker, utterance)
                    break

    # --- typed commands --------------------------------------------------------------------

    async def _react(self, msg: Message) -> None:
        """Feedback for a typed command that the agent accepted."""
        try:
            await msg.add_reaction(THUMBS_UP)
        except Exception as exc:  # noqa: BLE001 - for example no permission to add reactions
            log_server.warning("The reaction was not added: %s", exc)

    async def _set_hourglass(self, msg: Message, on: bool) -> None:
        """Show or remove the hourglass of a typed command that waits for the busy agent."""
        key = getattr(msg, "id", None) or id(msg)
        async with self._reaction_lock:
            if (key in self._hourglass) == on:
                return
            try:
                if on:
                    self._hourglass.add(key)
                    await msg.add_reaction(HOURGLASS)
                else:
                    self._hourglass.discard(key)
                    await msg.remove_reaction(HOURGLASS, self.bot.user)
            except Exception as exc:  # noqa: BLE001 - for example no permission to add reactions
                log_server.warning("The hourglass was not changed: %s", exc)

    async def _typed(self, msg: Message, text: str) -> None:
        """Give a typed command to the voice client. Show the hourglass while it waits, then the reaction."""
        def queued(on: bool) -> None:
            asyncio.get_running_loop().create_task(self._set_hourglass(msg, on))

        if self.voice.agent_working:
            await self._set_hourglass(msg, True)
        done = self.voice.typed(str(msg.author.id), text, self.values.get_str("discord.typed_mode"), queued)
        accepted = await done
        await self._set_hourglass(msg, False)
        if accepted:
            await self._react(msg)

    # --- Discord -----------------------------------------------------------------------------

    async def _on_ready(self) -> None:
        if self._ready:
            return
        self._ready = True
        log_watchdog.info("Discord connected as %s", self.bot.user)
        guilds = ", ".join(f"{g.name} ({g.id})" for g in self.bot.guilds) or "none"
        log_watchdog.info("Discord servers of the bot: %s", guilds)
        if self.values.get_int("discord.guild_id") not in {g.id for g in self.bot.guilds}:
            log_watchdog.error("The bot is not a member of the server %s. Invite it with the OAuth2 URL "
                               "of the Discord Developer Portal", self.values.get("discord.guild_id"))
        log_channel = await self._channel("discord.log_channel_id")
        if log_channel is not None:
            async def send_log(text: str) -> None:
                await log_channel.send(text, allowed_mentions=self.discord.AllowedMentions.none())
            self.channel_log.attach(send_log)
        else:
            log_watchdog.error("The log channel %s is not available", self.values.get("discord.log_channel_id"))
        if await self._channel("discord.text_channel_id") is None:
            log_watchdog.error("The text channel %s is not available", self.values.get("discord.text_channel_id"))
        await self.voice.start()
        loop = asyncio.get_running_loop()
        self._tasks += [loop.create_task(self._segment_timer()), loop.create_task(self._voice_watchdog()),
                        loop.create_task(self._heartbeat())]
        channel = await self._channel("discord.voice_channel_id")
        if channel is None:
            log_watchdog.error("The voice channel %s is not available", self.values.get("discord.voice_channel_id"))
        else:
            await self._voice_presence(channel)

    # --- voice presence: join when an allowed user is in the channel, leave when no user is ---

    def _users_in(self, channel: VoiceChannel) -> list[int]:
        """The IDs of the users (not bots) in the voice channel."""
        users: list[int] = []
        for user_id in channel.voice_states:
            if self.bot.user is not None and user_id == self.bot.user.id:
                continue
            member = channel.guild.get_member(user_id)
            if member is not None and member.bot:
                continue
            users.append(user_id)
        return users

    def _connected(self) -> bool:
        return self._vc is not None and self._vc.is_connected()

    async def _voice_presence(self, channel: VoiceChannel) -> None:
        """Join or leave the voice channel to match the users in it."""
        async with self._voice_lock:
            users = self._users_in(channel)
            allowed = [u for u in users if bot_settings.user_allowed(self.values.get_list("discord.allowed_user_ids"), u)]
            if not self._connected() and allowed:
                await self._join_voice(channel)
            elif self._connected() and not users:
                await self._leave_voice("no user is in the channel")

    async def _on_voice_state_update(self, member: Member, before: VoiceState, after: VoiceState) -> None:
        if member.bot:
            return
        target = self.values.get_int("discord.voice_channel_id")
        changed = {c.id for c in (before.channel, after.channel) if c is not None}
        if target not in changed:
            return
        if before.channel is not None and after.channel is not None and before.channel.id == after.channel.id:
            return      # the same channel: e.g. mute, deafen or a stream; no join and no leave
        channel = after.channel if after.channel is not None and after.channel.id == target else before.channel
        log_capture.info("User %s %s the voice channel", member.id,
                         "joined" if after.channel is not None and after.channel.id == target else "left")
        await self._voice_presence(channel)

    async def _join_voice(self, channel: VoiceChannel) -> bool:
        from .capture import ForwardSink

        try:
            if self._vc is not None:
                with contextlib.suppress(Exception):
                    await self._vc.disconnect(force=True)
            vc: DiscordVoice = await channel.connect(timeout=30, reconnect=True)
            self._vc = vc
            vc.start_recording(ForwardSink(asyncio.get_running_loop(), self.on_audio))
        except Exception as exc:  # noqa: BLE001
            log_watchdog.warning("Voice join failed: %s", exc)
            return False
        log_capture.info("Voice connected to %s", channel.name)
        self.voice.start_session()
        await self.voice.listen_sound()
        return True

    async def _leave_voice(self, reason: str) -> None:
        vc, self._vc = self._vc, None
        if vc is not None:
            with contextlib.suppress(Exception):
                vc.stop_recording()
            with contextlib.suppress(Exception):
                await vc.disconnect(force=True)
        self.voice.reset_segmenters()
        self.voice.end_session()
        log_capture.info("Voice left: %s", reason)

    async def _channel(self, key: str) -> VoiceChannel | None:
        """Find a channel of the configuration. Log the reason if the bot cannot use it."""
        channel_id = self.values.get_int(key)
        channel = self.bot.get_channel(channel_id)
        if channel is not None:
            return channel
        try:
            return await self.bot.fetch_channel(channel_id)
        except self.discord.Forbidden:
            log_watchdog.error("%s %s: the bot has no permission to view this channel", key, channel_id)
        except self.discord.NotFound:
            log_watchdog.error("%s %s: no such channel, or the bot is not a member of its server", key, channel_id)
        except self.discord.HTTPException as exc:
            log_watchdog.error("%s %s: Discord error: %s", key, channel_id, exc)
        return None

    async def _voice_watchdog(self) -> None:
        """Join again after a lost connection, if an allowed user is still in the channel."""
        while True:
            await asyncio.sleep(self.values.get_float("watchdog.voice_rejoin_s"))
            channel = self.bot.get_channel(self.values.get_int("discord.voice_channel_id"))
            if channel is None:
                continue
            was_connected = self._connected()
            await self._voice_presence(channel)
            vc = self._vc
            if not was_connected and self._connected():
                log_watchdog.info("Voice joined again")
            elif vc is not None and vc.is_connected() and not vc.is_recording():
                log_watchdog.info("Voice recording stopped; start again")
                from .capture import ForwardSink
                with contextlib.suppress(Exception):
                    vc.start_recording(ForwardSink(asyncio.get_running_loop(), self.on_audio))

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(self.values.get_float("watchdog.heartbeat_s"))
            vc = self._vc
            log_watchdog.debug("Health: voice %s, agent %s, state %s, free memory %s MB",
                               "connected" if vc is not None and vc.is_connected() else "not connected",
                               "connected" if self.voice.agents.connected else "not connected",
                               self.voice.state, gitinfo.free_memory_mb())

    async def _on_message(self, msg: Message) -> None:
        if msg.author.bot:
            return
        channel_id = msg.channel.id
        allowed = bot_settings.user_allowed(self.values.get_list("discord.allowed_user_ids"), msg.author.id)
        if channel_id == self.values.get_int("discord.command_channel_id"):
            if not allowed:
                return
            output = await self.menu.handle(msg.content)
            for part in pack(output.splitlines()):
                await msg.channel.send(part, allowed_mentions=self.discord.AllowedMentions.none())
            if self._restart_pending:
                await self._close_for_restart()
        elif channel_id == self.values.get_int("discord.text_channel_id"):
            # The text chat of the voice channel is not used: the bot ignores it.
            if not allowed:
                return
            text = msg.content.strip()
            if not text:
                return
            # Accept typed commands in each state. They wait in the queue of the voice client.
            self._tasks.append(asyncio.get_running_loop().create_task(self._typed(msg, text)))

    def _bot_status(self) -> list[str]:
        vc = self._vc
        lines = self.voice.status_lines()
        lines.insert(2, f"voice connection: {'connected' if vc is not None and vc.is_connected() else 'not connected'}")
        return lines

    async def run(self) -> int:
        await asyncio.to_thread(self.voice.load_models)
        try:
            token = bot_settings.bot_token(self.conf)
            await self.bot.start(self.store.get_secret(vault=self.creds.vault, system=token.system, key=token.key))
        except Exception:  # noqa: BLE001
            # After close() for a restart, Pycord can fail on its closed session. That is not an error.
            if self.exit_code != RESTART:
                raise
        finally:
            for task in self._tasks:
                task.cancel()
            await self.channel_log.flush_once()
            await self.channel_log.close_async()
            await self.voice.close()
        return self.exit_code


def main() -> int:
    prepared = prepare(bot_settings.load_for_start, lambda conf: [bot_settings.bot_token(conf)])
    if prepared is None:
        return 1
    conf, creds, store = prepared

    async def start() -> int:
        bot = VoiceBot(conf, creds, store)
        logs.add_handler(bot.channel_log, by_level=True)
        # After the log channel handler: the start line also goes to the log channel.
        log_watchdog.info("Voice client starts, version %s", gitinfo.version(settings.PROJECT))
        return await bot.run()

    try:
        return asyncio.run(start())
    except KeyboardInterrupt:
        return 0
    except Exception:  # noqa: BLE001 - write the cause to the log, then let Docker restart
        log_watchdog.exception("The bot stopped with an error")
        return 1
