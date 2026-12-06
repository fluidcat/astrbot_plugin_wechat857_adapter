import base64
import io
from typing import TYPE_CHECKING

from PIL import Image as PILImage

from astrbot.api.event import AstrMessageEvent, MessageChain
from astrbot.api.platform import AstrBotMessage, PlatformMetadata
from astrbot.core.platform import MessageType

from .wechat857_sender import WeChat857Sender
from .wechat857_trace import current, resume_trace

if TYPE_CHECKING:
    from .wechat857_adapter import WeChat857Adapter


class WeChat857Event(AstrMessageEvent):

    def __init__(
            self,
            message_str: str,
            message_obj: AstrBotMessage,
            platform_meta: PlatformMetadata,
            session_id: str,
            adapter: "WeChat857Adapter",  # 传递适配器实例
    ):
        super().__init__(message_str, message_obj, platform_meta, session_id)
        self.message_obj = message_obj  # Save the full message object
        self.adapter = adapter  # Save the adapter instance
        # 事件会被投递到另一个 task 处理，这里把接收段的追踪上下文存下来
        self.trace_ctx = current()

    def get_message_outline(self) -> str:
        """重写此方法以规避核心框架的遍历问题，安全生成消息概要。
        兼容 self.message_obj.message 既可能是 MessageChain 也可能是 list 的情况。
        """
        if not self.message_obj or not self.message_obj.message:
            return ""

        # 核心修复：确保在遍历前调用 .get_chain()
        chain = self.message_obj.message
        if isinstance(chain, MessageChain):
            iterable_chain = chain.chain
        else:  # 如果它已经是列表，则直接使用
            iterable_chain = chain

        return super()._outline_chain(iterable_chain)

    @resume_trace
    async def send(self, message: MessageChain):
        self.session_id = self.session_id.removesuffix("_wxid")
        sent = await WeChat857Sender(
            self.adapter,
            self.session_id,
            group_id=self.get_group_id(),
            sender_id=self.get_sender_id(),
            is_group=self.message_obj.type == MessageType.GROUP_MESSAGE,
        ).send(message)
        if sent:
            self._has_send_oper = True

    @staticmethod
    def _validate_base64(b64: str) -> bytes:
        return base64.b64decode(b64, validate=True)

    @staticmethod
    def _compress_image(data: bytes) -> str:
        img = PILImage.open(io.BytesIO(data))
        buf = io.BytesIO()
        if img.format == "JPEG":
            img.save(buf, "JPEG", quality=80)
        else:
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")
            img.save(buf, "JPEG", quality=80)
        # logger.info("图片处理完成！！！")
        return base64.b64encode(buf.getvalue()).decode()