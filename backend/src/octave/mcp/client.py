"""MCP client façade — the second of two modules importing ``mcp``.

Role (design spec quarantine rule): all MCP semantics live here — sessions,
requests, results, and the boundary where SDK exceptions are translated to
``octave.mcp.errors``. SDK types never appear in public signatures.
"""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from types import TracebackType
from typing import Any, cast

import anyio
from anyio.streams.memory import (
    MemoryObjectReceiveStream,
    MemoryObjectSendStream,
)
from mcp import ClientSession
from mcp.client.session import MessageHandlerFnT
from mcp.shared.exceptions import McpError as SdkMcpError
from mcp.shared.message import SessionMessage
from mcp.types import (
    INTERNAL_ERROR,
    METHOD_NOT_FOUND,
    ClientNotification,
    ClientRequest,
    CreateMessageRequestParams,
    CreateMessageResult,
    ElicitRequestParams,
    ElicitResult,
    ErrorData,
    InitializeResult,
    ListRootsResult,
)
from mcp.types import TextContent as SdkTextContent
from pydantic import BaseModel, ConfigDict

from octave.mcp.config import McpSettings, ServerConfig
from octave.mcp.errors import (
    McpConnectionError,
    McpError,
    McpNotConnectedError,
    McpRpcError,
    McpTimeoutError,
)
from octave.mcp.transport import TransportStreams, open_transport
from octave.mcp.types import (
    InboundRequestHandler,
    Notification,
    ServerInfo,
    ToolContent,
    ToolInfo,
    ToolResult,
)

__all__ = ["McpClient"]

INBOUND_SAMPLING = "sampling/createMessage"
INBOUND_LIST_ROOTS = "roots/list"
INBOUND_ELICITATION = "elicitation/create"

SUPPORTED_INBOUND_METHODS = frozenset(
    {INBOUND_SAMPLING, INBOUND_LIST_ROOTS, INBOUND_ELICITATION}
)
"""The only inbound methods the SDK's ``ClientRequest`` union can parse; any
other method string fails at registration, not silently on the wire."""

logger = logging.getLogger(__name__)

TransportFactory = Callable[
    [ServerConfig], AbstractAsyncContextManager[TransportStreams]
]
"""Seam letting tests inject in-memory streams instead of a real transport.
``open_transport`` itself satisfies this protocol (``@asynccontextmanager``)."""


class _MonitoredReadStream:
    """Delegating wrapper that reports unexpected stream end as server death.

    Implements the subset of the anyio receive-stream interface the SDK
    session uses (``receive``, async iteration, ``aclose``, async context
    manager). On ``EndOfStream``, a closed/broken resource, or an
    ``Exception`` item — the signals SDK ``stdio_client`` emits when the
    subprocess dies — calls ``on_death(reason)`` once, then forwards the
    signal unchanged so SDK behavior is untouched.
    """

    def __init__(
        self,
        inner: MemoryObjectReceiveStream[SessionMessage | Exception],
        on_death: Callable[[str], None],
    ) -> None:
        self._inner = inner
        self._on_death = on_death
        self._reported = False

    def _report(self, reason: str) -> None:
        if not self._reported:
            self._reported = True
            self._on_death(reason)

    async def receive(self) -> SessionMessage | Exception:
        try:
            item = await self._inner.receive()
        except (
            anyio.EndOfStream,
            anyio.ClosedResourceError,
            anyio.BrokenResourceError,
        ) as exc:
            self._report(f"read stream {type(exc).__name__}")
            raise
        if isinstance(item, Exception):
            self._report(f"read stream delivered {type(item).__name__}: {item}")
        return item

    def __aiter__(self) -> AsyncIterator[SessionMessage | Exception]:
        return self

    async def __anext__(self) -> SessionMessage | Exception:
        try:
            return await self.receive()
        except anyio.EndOfStream:
            raise StopAsyncIteration from None

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def __aenter__(self) -> "_MonitoredReadStream":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()


class _RawOutboundMessage(BaseModel):
    """Permissive request/notification envelope for the raw escape hatch.

    The SDK session serializes outbound messages with
    ``model_dump(by_alias=True, mode="json", exclude_none=True)`` — this
    shape dumps to exactly ``{"method": …, "params": …}`` and carries any
    method name, bypassing the SDK's typed union without touching its wire
    behavior (ID correlation, error raising stay the session's job).
    """

    model_config = ConfigDict(extra="allow")

    method: str
    params: dict[str, Any] | None = None


class _RawResultModel(BaseModel):
    """Accepts any result payload; the escape hatch returns it as a dict."""

    model_config = ConfigDict(extra="allow")


def _params_to_dict(params: BaseModel | None) -> dict[str, Any]:
    """Normalize SDK params to a plain dict, matching notification fan-out."""
    if params is None:
        return {}
    return dict(params.model_dump(by_alias=True, mode="json", exclude_none=True))


class McpClient:
    """Typed façade over one MCP server connection.

    Safe for concurrent use within one event loop (same contract as
    ``InferenceAdapter``): request-ID correlation is the SDK session's job,
    so many ``call_tool``/``send_request`` calls may be in flight.
    """

    def __init__(
        self,
        *,
        transport_factory: TransportFactory = open_transport,
        settings: McpSettings | None = None,
        on_lost: Callable[[str], None] | None = None,
    ) -> None:
        self._transport_factory = transport_factory
        self._settings = settings or McpSettings()
        self._on_lost = on_lost
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self._server_info: ServerInfo | None = None
        self._notification_senders: list[MemoryObjectSendStream[Notification]] = []
        self._connected = False
        self._closing = False
        self._death_reason: str | None = None
        self._request_scopes: set[anyio.CancelScope] = set()
        self._request_handlers: dict[str, InboundRequestHandler] = {}
        self._config: ServerConfig | None = None

    def update_settings(self, settings: McpSettings) -> None:
        """Swap the held settings reference (issue #58, lazy apply).

        Safe because every timeout/budget read in this class goes through
        ``self._settings.<field>`` at operation time — nothing captures a
        scalar at construction. Already-in-flight operations keep the old
        budget; the next operation uses the new one.
        """
        self._settings = settings

    async def connect(self, config: ServerConfig) -> None:
        """Open transport + session and run the MCP initialize handshake."""
        if self._session is not None:
            raise McpError("Already connected — call aclose() first")
        self._death_reason = None
        stack = AsyncExitStack()
        try:
            streams = await stack.enter_async_context(self._transport_factory(config))
            monitored = _MonitoredReadStream(streams.read, self._on_transport_death)
            session_kwargs: dict[str, Any] = {}
            if INBOUND_SAMPLING in self._request_handlers:
                session_kwargs["sampling_callback"] = self._on_sampling
            if INBOUND_ELICITATION in self._request_handlers:
                session_kwargs["elicitation_callback"] = self._on_elicitation
            if INBOUND_LIST_ROOTS in self._request_handlers:
                session_kwargs["list_roots_callback"] = self._on_list_roots
            session = await stack.enter_async_context(
                ClientSession(
                    cast(
                        MemoryObjectReceiveStream[SessionMessage | Exception],
                        monitored,
                    ),
                    streams.write,
                    # ``*args`` absorbs both SDK handler conventions, so it
                    # can't structurally match the two-arg Protocol — cast.
                    message_handler=cast(MessageHandlerFnT, self._on_inbound_message),
                    **session_kwargs,
                )
            )
            init = await self._await_initialize(session)
        except TimeoutError as exc:
            await stack.aclose()
            raise McpTimeoutError(
                f"initialize handshake timed out after "
                f"{self._settings.initialize_timeout_seconds}s"
            ) from exc
        except (FileNotFoundError, PermissionError) as exc:
            await stack.aclose()
            raise McpConnectionError(f"Could not spawn server process: {exc}") from exc
        except McpError:
            await stack.aclose()
            raise
        except Exception:
            # Config, transport, or handshake failure — unwind the stack
            # before re-raising so a half-open connection never leaks.
            await stack.aclose()
            raise
        self._stack = stack
        self._session = session
        self._config = config
        self._connected = True
        self._server_info = ServerInfo(
            name=init.serverInfo.name,
            version=init.serverInfo.version,
            # The SDK types protocolVersion as ``str | int`` (legacy drafts
            # used integers); normalize to str for Octave's typed boundary.
            protocol_version=str(init.protocolVersion),
        )

    def _on_transport_death(self, reason: str) -> None:
        """Monitor callback: mark disconnected, record the reason, log.

        Runs inside the SDK receive loop, so it cannot await — it does NOT
        unwind the exit stack; ``aclose()``/``restart()`` do the teardown.
        Suppressed while ``aclose()`` is tearing down intentionally.
        """
        if self._closing:
            return  # intentional teardown, not a death
        self._connected = False
        self._death_reason = reason
        logger.warning("MCP server connection lost | reason=%s", reason)
        for scope in list(self._request_scopes):
            scope.cancel()
        self._fire_lost("death")

    def _fire_lost(self, reason: str) -> None:
        """Notify the manager of a lost connection; never break the client.

        ``reason`` is ``"death"`` (transport died) or ``"timeout"`` (a request
        timed out — the server may be wedged). Synchronous; exceptions from
        the hook are suppressed so a manager bug can never corrupt the
        client's own error reporting.
        """
        if self._on_lost is None:
            return
        try:
            self._on_lost(reason)
        except Exception:
            logger.warning("MCP on_lost hook raised", exc_info=True)

    async def _await_initialize(self, session: ClientSession) -> InitializeResult:
        """Run the handshake under a death-cancellable scope + timeout.

        If the subprocess dies mid-handshake the monitor cancels the scope;
        the death surfaces as ``McpConnectionError`` instead of a misleading
        ``McpTimeoutError`` after the full initialize timeout.
        """
        scope = anyio.CancelScope()
        self._request_scopes.add(scope)
        try:
            with scope:
                with anyio.fail_after(self._settings.initialize_timeout_seconds):
                    init = await session.initialize()
        finally:
            self._request_scopes.discard(scope)
        if scope.cancelled_caught:
            raise McpConnectionError(
                f"Server process exited during initialize: {self._death_reason}"
            )
        return init

    async def aclose(self) -> None:
        """Unwind the connection (terminate subprocess / close HTTP). Idempotent.

        Sets the closing flag first so the read-stream monitor treats the
        teardown as an intentional close, not a subprocess death.
        """
        self._closing = True
        self._connected = False
        stack = self._stack
        self._stack = None
        self._session = None
        self._server_info = None
        self._death_reason = None
        if stack is not None:
            try:
                await stack.aclose()
            except Exception:
                # Teardown noise from a connection that is already dying —
                # the SDK surfaces child-task crashes at context exit. The
                # connection is going away regardless; don't mask the caller.
                logger.debug("MCP connection teardown error suppressed", exc_info=True)
        self._closing = False

    @property
    def is_connected(self) -> bool:
        """True between a successful ``connect()`` and ``aclose()`` or death.

        Cheap synchronous flag — no I/O. Observers (health checks, UI) poll
        this instead of pinging; callers learn of death via
        ``McpConnectionError``.
        """
        return self._connected

    async def restart(self) -> None:
        """Manually restart the connection: teardown, respawn, re-handshake.

        Uses the config from the last successful ``connect()``. Spawn or
        handshake failures raise (normally ``McpConnectionError``) with the
        client left disconnected and the config retained, so ``restart()``
        is retryable. Lifecycle operations are single-caller by contract —
        the same convention as ``connect()``/``aclose()``.
        """
        if self._config is None:
            raise McpNotConnectedError(
                "cannot restart: connect() has never been called"
            )
        config = self._config
        await self.aclose()
        try:
            await self.connect(config)
        except McpError:
            logger.exception("MCP server restart failed")
            raise
        logger.info("MCP server connection restarted")

    @property
    def server_info(self) -> ServerInfo:
        """Server identity captured from the initialize handshake."""
        if self._server_info is None:
            raise McpNotConnectedError("No server info — connect() first")
        return self._server_info

    async def ping(self) -> bool:
        """Round-trip liveness check."""
        session = self._require_session("ping")
        await self._run("ping", session.send_ping())
        return True

    async def list_tools(self) -> list[ToolInfo]:
        """Tools advertised by the server, mapped to Octave types.

        Follows the ``tools/list`` pagination contract: keeps requesting
        with the server's ``nextCursor`` until it is null, concatenating
        pages. Each page is a separate request under ``_run`` (own
        timeout and death-cancel scope).

        Raises ``McpError`` if the server has not terminated pagination
        within ``settings.list_tools_max_pages`` pages.
        """
        session = self._require_session("list_tools")
        tools: list[ToolInfo] = []
        cursor: str | None = None
        for page_no in range(1, self._settings.list_tools_max_pages + 1):
            result = await self._run(
                f"list_tools(page {page_no})", session.list_tools(cursor=cursor)
            )
            tools.extend(
                ToolInfo(
                    name=tool.name,
                    description=tool.description,
                    input_schema=dict(tool.inputSchema),
                )
                for tool in result.tools
            )
            cursor = result.nextCursor
            if cursor is None:
                if page_no > 1:
                    logger.debug(
                        "list_tools pagination complete | pages=%s tools=%s",
                        page_no,
                        len(tools),
                    )
                return tools
        raise McpError(
            f"list_tools exceeded {self._settings.list_tools_max_pages} pages "
            "without a null nextCursor — server is not paginating correctly"
        )

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> ToolResult:
        """Invoke a tool. MCP-level tool failure comes back as
        ``ToolResult(is_error=True)``; a JSON-RPC error raises ``McpRpcError``.
        Non-text content blocks are skipped (deferred — see spec follow-ups)."""
        session = self._require_session("call_tool")
        result = await self._run(
            f"call_tool({name})", session.call_tool(name, arguments=arguments or {})
        )
        content: list[ToolContent] = []
        for block in result.content:
            if isinstance(block, SdkTextContent):
                content.append(ToolContent(kind="text", text=block.text))
        return ToolResult(content=content, is_error=bool(result.isError))

    async def send_request(
        self, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Raw JSON-RPC escape hatch: any method, raw dict result.

        Covers methods the façade hasn't typed yet without leaking SDK types.
        """
        session = self._require_session(f"send_request({method})")
        result = await self._run(
            method,
            session.send_request(
                cast(ClientRequest, _RawOutboundMessage(method=method, params=params)),
                cast("type[Any]", _RawResultModel),
            ),
        )
        return dict(result.model_dump())

    async def send_notification(
        self, method: str, params: dict[str, Any] | None = None
    ) -> None:
        """Raw JSON-RPC notification (fire-and-forget)."""
        session = self._require_session(f"send_notification({method})")
        message = _RawOutboundMessage(method=method, params=params)
        await self._run(
            method,
            session.send_notification(cast(ClientNotification, message)),
        )

    def subscribe_notifications(self) -> AsyncIterator[Notification]:
        """A private stream of inbound server→client notifications.

        Registration happens at call time (not first ``__anext__``) so a
        notification sent immediately after subscribing is buffered, not
        dropped. Close the returned iterator when done.
        """
        send, receive = anyio.create_memory_object_stream[Notification](
            max_buffer_size=100
        )
        self._notification_senders.append(send)
        return self._drain_notifications(receive, send)

    async def _drain_notifications(
        self,
        receive: MemoryObjectReceiveStream[Notification],
        send: MemoryObjectSendStream[Notification],
    ) -> AsyncIterator[Notification]:
        try:
            async for notification in receive:
                yield notification
        finally:
            if send in self._notification_senders:
                self._notification_senders.remove(send)
            await send.aclose()
            await receive.aclose()

    def set_request_handler(self, method: str, handler: InboundRequestHandler) -> None:
        """Register the handler for one inbound server→client request method.

        Registration before ``connect()`` wires the SDK callback (and advertises
        the capability) at handshake. Registration on a live session is stored
        but inert until the next ``connect()``/``restart()`` — the SDK has no
        mid-session setter and spec-pure servers only send requests for
        capabilities advertised at initialize.
        """
        if method not in SUPPORTED_INBOUND_METHODS:
            raise ValueError(
                f"unsupported inbound request method {method!r}; "
                f"supported: {sorted(SUPPORTED_INBOUND_METHODS)}"
            )
        self._request_handlers[method] = handler
        if self._session is not None:
            logger.warning(
                "Inbound handler for %s registered after connect(); "
                "takes effect on next restart()",
                method,
            )

    def remove_request_handler(self, method: str) -> None:
        """Drop a registered handler. No-op if absent.

        If the SDK callback was already wired for this method, it stays wired;
        the dispatcher then answers -32601 (method-not-found).
        """
        self._request_handlers.pop(method, None)

    async def _dispatch_inbound(
        self, method: str, params: BaseModel | None, result_model: type[BaseModel]
    ) -> Any:
        """Shared inbound-request path: look up, convert, await, validate.

        Returns an SDK result model or ``ErrorData`` (the SDK's native
        callback error channel — never raises into the session's receive
        loop). Handler bugs answer -32603; ``McpRpcError`` answers with its
        code verbatim; a missing handler answers -32601.
        """
        handler = self._request_handlers.get(method)
        if handler is None:
            return ErrorData(
                code=METHOD_NOT_FOUND, message=f"no handler registered for {method}"
            )
        try:
            result = await handler(_params_to_dict(params))
            return result_model.model_validate(result)
        except McpRpcError as exc:
            logger.warning(
                "Inbound request handler raised McpRpcError | method=%s code=%s",
                method,
                exc.code,
            )
            return ErrorData(code=exc.code, message=str(exc), data=exc.data)
        except Exception:
            logger.exception("Inbound request handler failed | method=%s", method)
            return ErrorData(code=INTERNAL_ERROR, message="internal error in handler")

    async def _on_sampling(
        self, context: Any, params: CreateMessageRequestParams
    ) -> Any:
        return await self._dispatch_inbound(
            INBOUND_SAMPLING, params, CreateMessageResult
        )

    async def _on_elicitation(self, context: Any, params: ElicitRequestParams) -> Any:
        return await self._dispatch_inbound(INBOUND_ELICITATION, params, ElicitResult)

    async def _on_list_roots(self, context: Any) -> Any:
        return await self._dispatch_inbound(INBOUND_LIST_ROOTS, None, ListRootsResult)

    async def _on_inbound_message(self, *args: Any) -> None:
        """``ClientSession`` message_handler: fan notifications to subscribers.

        ``*args`` absorbs both SDK call conventions — the current
        ``(context, message)`` and the older ``(message)`` — the message is
        always the last positional argument. Inbound server→client *requests*
        never reach here answered: the SDK answers them itself unless a
        callback is registered — the seam where a request-handler registry
        plugs in later (design decision 4).
        """
        message = args[-1]
        root = getattr(message, "root", message)
        method = getattr(root, "method", None)
        if not isinstance(method, str):
            return  # not a notification — nothing to fan out
        raw_params = getattr(root, "params", None)
        if raw_params is not None and hasattr(raw_params, "model_dump"):
            params = dict(
                raw_params.model_dump(by_alias=True, mode="json", exclude_none=True)
            )
        else:
            params = dict(getattr(raw_params, "root", raw_params) or {})
        for send in list(self._notification_senders):
            try:
                send.send_nowait(Notification(method=method, params=params))
            except (anyio.BrokenResourceError, anyio.ClosedResourceError):
                # Subscriber went away; drop it silently.
                self._notification_senders.remove(send)
            except anyio.WouldBlock:
                pass  # subscriber buffer full — drop the notification

    def _require_session(self, operation: str) -> ClientSession:
        if self._session is None:
            raise McpNotConnectedError(f"cannot {operation}: not connected")
        return self._session

    async def _run(self, operation: str, awaitable: Awaitable[Any]) -> Any:
        """Await ``awaitable`` under timeout + death-cancel scope; translate failures.

        An SDK ``McpError`` (a JSON-RPC error response on the wire) becomes
        ``McpRpcError`` carrying the code verbatim; timeout becomes
        ``McpTimeoutError``; a dead transport (death-cancelled scope, or a
        closed/broken stream) becomes ``McpConnectionError``. Genuine outer
        cancellation propagates untouched — only scopes this client cancelled
        are converted. Callers only ever catch Octave types.
        """
        if not self._connected:
            raise McpConnectionError(
                f"cannot {operation}: server connection lost "
                f"({self._death_reason or 'reason unknown'}); call restart()"
            )
        scope = anyio.CancelScope()
        self._request_scopes.add(scope)
        try:
            with scope:
                with anyio.fail_after(self._settings.request_timeout_seconds):
                    result = await awaitable
            if scope.cancelled_caught:
                raise McpConnectionError(
                    f"cannot {operation}: server process exited "
                    f"({self._death_reason or 'reason unknown'})"
                )
            return result
        except (anyio.ClosedResourceError, anyio.BrokenResourceError) as exc:
            raise McpConnectionError(
                f"cannot {operation}: server connection closed ({exc})"
            ) from exc
        except TimeoutError as exc:
            self._fire_lost("timeout")
            raise McpTimeoutError(
                f"{operation} timed out after {self._settings.request_timeout_seconds}s"
            ) from exc
        except SdkMcpError as exc:
            raise McpRpcError(
                exc.error.message, code=exc.error.code, data=exc.error.data
            ) from exc
        finally:
            self._request_scopes.discard(scope)
