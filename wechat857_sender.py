import asyncio
import os
from pathlib import Path
from typing import TYPE_CHECKING

from astrbot.api.event import MessageChain
from astrbot.core.message.components import (
    At,
    File,
    Image,
    Music,
    Plain,
    Record,
    Video,
)

from .wechat857_trace import logger

if TYPE_CHECKING:
    from .wechat857_adapter import WeChat857Adapter


class WeChat857Sender:
    """把 MessageChain 按组件发送到指定微信会话。

    事件发送（``WeChat857Event.send``）和主动发送（``send_by_session``）共用这一份
    分发逻辑，避免调用方为了复用它而构造一个只用于发送的假事件。
    """

    def __init__(
        self,
        adapter: "WeChat857Adapter",
        session_id: str,
        *,
        group_id: str = "",
        sender_id: str = "",
        is_group: bool = False,
    ) -> None:
        self.adapter = adapter
        self.session_id = session_id.removesuffix("_wxid")
        self.group_id = group_id
        self.sender_id = sender_id
        self.is_group = is_group

    @property
    def target(self) -> str:
        """实际发送目标：群号优先，其次发送者，最后回落到会话 ID。"""
        return self.group_id or self.sender_id or self.session_id

    async def send(self, message: MessageChain) -> bool:
        """发送整条消息链。

        Args:
            message: 待发送的消息链。

        Returns:
            是否真正执行了发送；禁言时返回 False。
        """
        if self.adapter.mute_bot:
            logger.warning(
                f"platform[{self.adapter.meta().id}]已开启禁言，停止回复任何消息"
            )
            return False

        if any(isinstance(comp, At) for comp in message.chain) and any(
            isinstance(comp, Plain) for comp in message.chain
        ):
            await self._send_at_text(message)
            return True

        for comp in message.chain:
            await asyncio.sleep(1)
            if isinstance(comp, Plain):
                await self._send_text(comp)
            elif isinstance(comp, At):
                await self._send_at(comp)
            elif isinstance(comp, Image):
                await self._send_image(comp)
            elif isinstance(comp, Record):
                await self._send_voice(comp)
            elif isinstance(comp, Video):
                await self._send_video(comp)
            elif isinstance(comp, File):
                await self._send_file(comp)
            elif isinstance(comp, Music):
                await self._send_music(comp)
        return True

    async def _send_image(self, comp: Image) -> None:
        file_path = await comp.convert_to_file_path()
        if hasattr(comp, "cdn_xml"):
            await self.adapter.client.send_cdn_img_msg(self.target, comp.cdn_xml)
        else:
            await self.adapter.client.send_image_message(self.target, Path(file_path))

    async def _send_at_text(self, message: MessageChain) -> None:
        ats = []
        at_text = ""
        plain = ""
        for comp in message.chain:
            if isinstance(comp, At):
                ats.append(comp.qq)
                at_text += f"@{comp.name or comp.qq}\u2005"
            elif isinstance(comp, Plain):
                plain = comp.text
        await self.adapter.client.send_text_message(self.target, at_text + plain, ats)

    async def _send_at(self, comp: At) -> None:
        if not self.is_group:
            return
        at_text = comp.name or comp.qq
        await self.adapter.client.send_text_message(
            self.target, f"@{at_text}\u2005", [at_text]
        )

    async def _send_text(self, comp: Plain) -> None:
        await self.adapter.client.send_text_message(self.target, comp.text)

    async def _send_voice(self, comp: Record) -> None:
        if hasattr(comp, "cdn_xml"):
            await self.adapter.client.send_cdn_file_msg(self.target, comp.cdn_xml)
        else:
            record_path = await comp.convert_to_file_path()
            ext = os.path.splitext(record_path)[1].lower()[1:]
            await self.adapter.client.send_voice_message(
                self.target, Path(record_path), ext
            )

    async def _send_video(self, comp: Video) -> None:
        if hasattr(comp, "cdn_xml"):
            await self.adapter.client.send_cdn_video_msg(self.target, comp.cdn_xml)
        else:
            record_path = await comp.convert_to_file_path()
            ext = os.path.splitext(record_path)[1].lower()[1:]
            await self.adapter.client.send_video_message(
                self.target, Path(record_path), ext
            )

    async def _send_file(self, comp: File) -> None:
        if hasattr(comp, "cdn_xml"):
            await self.adapter.client.send_cdn_file_msg(self.target, comp.cdn_xml)
        else:
            raise NotImplementedError("暂不支持发送本地文件")

    async def _send_music(self, comp: Music) -> None:
        await self.adapter.client.send_app_message(self.target, comp.content, 3)