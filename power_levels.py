import asyncio
from typing import Type

from maubot import Plugin, MessageEvent
from maubot.handlers import command
from mautrix.types import EventType, RoomID
from mautrix.util.config import BaseProxyConfig, ConfigUpdateHelper


def serialize_content(content) -> dict:
    if hasattr(content, "serialize"):
        return content.serialize()
    if isinstance(content, dict):
        return content
    return {}


class Config(BaseProxyConfig):
    def do_update(self, helper: ConfigUpdateHelper) -> None:
        helper.copy("rooms")
        helper.copy("allowed_users")
        helper.copy("users")
        helper.copy("delay")


class PowerLevels(Plugin):

    async def start(self) -> None:
        self.config.load_and_update()
        self._cancel = False
        self._task: asyncio.Task | None = None

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()

    @classmethod
    def get_config_class(cls) -> Type[BaseProxyConfig]:
        return Config

    def _is_allowed(self, sender: str) -> bool:
        allowed = self.config["allowed_users"] or []
        return not allowed or sender in allowed

    async def _resolve_room(self, room: str) -> RoomID:
        if room.startswith("#"):
            resp = await self.client.resolve_room_alias(room)
            return resp.room_id
        return RoomID(room)

    async def _apply_levels(self, evt: MessageEvent, rooms: list[str]) -> None:
        configured_users = self.config["users"] or {}
        delay = self.config["delay"] or 0.5
        applied = 0
        skipped = 0
        errors = []

        for room in rooms:
            if self._cancel:
                break

            try:
                room_id = await self._resolve_room(room)
            except Exception as e:
                errors.append(f"{room}: failed to resolve — {e}")
                continue

            try:
                raw = await self.client.get_state_event(
                    room_id, EventType.ROOM_POWER_LEVELS, ""
                )
                content = serialize_content(raw)
            except Exception as e:
                errors.append(f"{room}: failed to read power levels — {e}")
                continue

            current_users = content.get("users") or {}

            needs_update = False
            for user, level in configured_users.items():
                if current_users.get(user) != level:
                    needs_update = True
                    break

            if not needs_update:
                skipped += 1
                continue

            content.setdefault("users", {})
            for user, level in configured_users.items():
                content["users"][user] = level

            try:
                await self.client.send_state_event(
                    room_id, EventType.ROOM_POWER_LEVELS, content, state_key=""
                )
                applied += 1
            except Exception as e:
                errors.append(f"{room}: {e}")

            await asyncio.sleep(delay)

        cancelled = " (cancelled)" if self._cancel else ""
        msg = f"Power levels done{cancelled}: {applied} applied, {skipped} skipped"
        if errors:
            msg += f", {len(errors)} errors:\n" + "\n".join(errors)
        await evt.reply(msg)
        self._task = None

    @command.new("power", help="Manage power levels. Subcommands: apply, cancel, show")
    async def power(self, evt: MessageEvent) -> None:
        pass

    @power.subcommand("apply", help="Apply configured power levels to all rooms")
    async def apply(self, evt: MessageEvent) -> None:
        if not self._is_allowed(evt.sender):
            await evt.reply("You are not allowed to use this command.")
            return

        if self._task and not self._task.done():
            await evt.reply("A bulk operation is already running. Use `!power cancel` to stop it.")
            return

        rooms = self.config["rooms"] or []
        if not rooms:
            await evt.reply("No rooms configured.")
            return

        configured_users = self.config["users"] or {}
        if not configured_users:
            await evt.reply("No users configured.")
            return

        await evt.reply(f"Applying power levels across {len(rooms)} rooms...")

        self._cancel = False
        self._task = asyncio.create_task(self._apply_levels(evt, rooms))

    @power.subcommand("cancel", help="Cancel a running bulk operation")
    async def cancel(self, evt: MessageEvent) -> None:
        if not self._is_allowed(evt.sender):
            await evt.reply("You are not allowed to use this command.")
            return

        if not self._task or self._task.done():
            await evt.reply("No bulk operation is running.")
            return

        self._cancel = True
        await evt.reply("Cancelling bulk operation...")

    @power.subcommand("show", help="Show configured users and target power levels")
    async def show(self, evt: MessageEvent) -> None:
        if not self._is_allowed(evt.sender):
            await evt.reply("You are not allowed to use this command.")
            return

        configured_users = self.config["users"] or {}
        if not configured_users:
            await evt.reply("No users configured.")
            return

        lines = [f"{user}: {level}" for user, level in configured_users.items()]
        await evt.reply("Configured power levels:\n" + "\n".join(lines))
