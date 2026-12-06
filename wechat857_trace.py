"""插件自建的轻量日志追踪。

只做日志关联，不写入 AstrBot 的 traces.db：
trace_id 由模板从原始消息渲染（默认 ``{NewMsgId}``），span 名取日志所在函数名，
日志里表现为 ``[t=101295873 convert_message]`` 这样的前缀。

任意一条日志都可以用 ``extra={"trace": "...", "span": "..."}`` 单独指定
trace_id 和 span 名，不需要开闭上下文。
"""

import functools
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Iterator

from astrbot import logger as _base_logger


@dataclass(frozen=True)
class TraceCtx:
    """当前日志所属的追踪上下文。"""

    trace_id: str


_current: ContextVar[TraceCtx | None] = ContextVar("wechat857_trace", default=None)


class TraceFilter(logging.Filter):
    """有追踪上下文时，把 trace_id 和当前函数名拼到日志前面。"""

    _FLAG = "_wechat857_trace_filter"

    def filter(self, record: logging.LogRecord) -> bool:
        # 任一条日志都能用 extra={"trace": ..., "span": ...} 单独指定 id 和名字
        ctx = _current.get()
        trace_id = getattr(record, "trace", None) or (ctx.trace_id if ctx else None)
        if not trace_id:
            return True
        span_id = getattr(record, "span", None)
        # 拼在 msg 上而不是改 record 字段：console、文件、WebUI 三个 sink 都会带上
        span_tag = f"({span_id})" if span_id else ""
        record.msg = f"[{trace_id}{span_tag}] {record.msg}"
        return True


def _install_filter(target: logging.Logger) -> None:
    """挂载 filter；热重载时先替换旧实例，避免旧 filter 读失效的 ContextVar。

    Args:
        target: 要挂载的 logger。
    """
    for f in list(target.filters):
        if getattr(f, TraceFilter._FLAG, False):
            target.removeFilter(f)
    flt = TraceFilter()
    setattr(flt, TraceFilter._FLAG, True)
    target.addFilter(flt)


logger = _base_logger
_install_filter(logger)


@contextmanager
def trace(trace_id: str) -> Iterator[TraceCtx]:
    """为一条消息开启追踪上下文。

    Args:
        trace_id: 追踪 ID，通常用微信 MsgId。

    Yields:
        当前生效的追踪上下文。
    """
    ctx = TraceCtx(trace_id=str(trace_id))
    token = _current.set(ctx)
    try:
        yield ctx
    finally:
        _current.reset(token)


def current() -> TraceCtx | None:
    """取当前追踪上下文，没有则返回 None。"""
    return _current.get()


@contextmanager
def use_trace(ctx: TraceCtx | None) -> Iterator[None]:
    """恢复一个已保存的追踪上下文。

    事件会被投递到另一个 task 处理，ContextVar 不跨 task 传递，
    因此事件对象需要保存自己的 ctx，在发送时用它恢复日志前缀。

    Args:
        ctx: 之前保存的追踪上下文，None 时不做任何事。

    Yields:
        控制权。
    """
    if ctx is None:
        yield
        return
    token = _current.set(ctx)
    try:
        yield
    finally:
        _current.reset(token)


# trace_id 的默认生成规则：改这一行就能全局调整日志里的追踪 ID。
# 可用字段来自原始消息，例如 "{FromUserName}#{NewMsgId}"、"wx-{NewMsgId}"。
TRACE_ID_TEMPLATE = "{NewMsgId}"


def _flat_fields(message: dict[str, Any]) -> dict[str, Any]:
    """把 {"string": x} 这类包装字段拍平，方便模板直接取值。

    Args:
        message: 原始消息。

    Returns:
        拍平后的字段表。
    """
    flat: dict[str, Any] = {}
    for key, value in message.items():
        if isinstance(value, dict) and set(value) == {"string"}:
            flat[key] = value["string"]
        else:
            flat[key] = value
    return flat


class _TemplateFields(dict):
    """模板取不到字段时给空串，避免渲染中断。"""

    def __missing__(self, key: str) -> str:
        return ""


def _build_trace_id(
    message: Any,
    template: str | None,
    prefix: str,
) -> str:
    """按模板算出 trace_id。

    Args:
        message: 原始消息。
        template: 模板，None 时用模块级的 TRACE_ID_TEMPLATE。
        prefix: 前缀。

    Returns:
        trace_id 字符串。
    """
    if not isinstance(message, dict):
        return "unknown"
    fields = _TemplateFields(_flat_fields(message))
    try:
        raw = (template or TRACE_ID_TEMPLATE).format_map(fields)
    except (ValueError, IndexError):
        return "unknown"
    return f"{prefix}{raw}" if raw else "unknown"


def trace_by_message(
    fn=None,
    *,
    template: str | None = None,
    prefix: str = "",
    id_fn=None,
):
    """入口装饰器：把消息字段渲染成 trace_id。

    可直接使用，也可带参：``@trace_by_message(template="{FromUserName}#{NewMsgId}")``。

    Args:
        fn: 直接装饰时传入的函数；省略时返回装饰器。
        template: 取值模板，None 时用 TRACE_ID_TEMPLATE。
        prefix: trace_id 前缀。
        id_fn: 完全自定义取值，入参与被装饰方法一致（含 self），
            例如 ``id_fn=lambda self, msg: f"{self.bot_id}-{msg['NewMsgId']}"``。

    Returns:
        包装后的方法，或装饰器。
    """

    def decorator(func):
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            if id_fn is not None:
                trace_id = f"{prefix}{id_fn(*args, **kwargs)}"
            else:
                message = args[1] if len(args) > 1 else kwargs.get("message")
                trace_id = _build_trace_id(message, template, prefix)
            with trace(trace_id):
                return await func(*args, **kwargs)

        return wrapper

    return decorator(fn) if fn is not None else decorator


def resume_trace(fn):
    """恢复事件的追踪上下文，用于跨 task 的发送路径。

    Args:
        fn: 带 ``self.trace_ctx`` 属性的异步方法。

    Returns:
        包装后的方法。
    """

    @functools.wraps(fn)
    async def wrapper(self, *args, **kwargs):
        with use_trace(getattr(self, "trace_ctx", None)):
            return await fn(self, *args, **kwargs)

    return wrapper