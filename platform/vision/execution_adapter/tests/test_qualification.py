"""One private channel, one independently approved proposal generation."""

import asyncio
import hashlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from galadril_execution_adapter.local import LocalWorkerSession
from galadril_execution_adapter.qualification import (
    Artifact,
    ArtifactChannel,
    OutputChannel,
    OutputLimit,
    QualificationDenied,
    QualificationSession,
    Scope,
)
from galadril_execution_adapter.wire import Resources, serve
from galadril_plugin_runtime import PluginRegistry
from galadril_proposal_worker import ProposalBinding, ProposalWorker
from pydantic import JsonValue

_DATA = b'{"value":6}'
_ACK = b'{"version":1,"id":%d,"outcome":{"type":"ack"}}\n'
_RESULT = (
    b'{"version":1,"id":3,"outcome":{"type":"result","output":'
    b'{"type":"completed","output":{"proposal":{"square":36}}}}}\n'
)
_REPLY = _ACK % 1 + _ACK % 2 + _RESULT + _ACK % 4


def _scope() -> Scope:
    return Scope(
        generation="generation-1",
        tenant="tenant_a",
        profile="approved",
        entrypoint="square",
        binding=ProposalBinding(
            capability_id="example.square",
            capability_version="1.0.0",
            publication_sha256="a" * 64,
            artifact_sha256="b" * 64,
        ),
        resources=Resources(
            cpu_millis=1000, memory_bytes=1 << 28, gpu_millis=0, vram_bytes=0
        ),
        input_sha256=hashlib.sha256(_DATA).hexdigest(),
        deadline=asyncio.get_running_loop().time() + 10,
    )


class _Authority:
    def __init__(self, approved: Scope) -> None:
        self.approved = approved
        self.expected = b'{"square":36}'
        self.revoked = False
        self.admissions = 0
        self.revoke_before_execution = False

    async def admit(self, scope: Scope, data: bytes) -> bool:
        self.admissions += 1
        if self.admissions == 2 and self.revoke_before_execution:
            return False
        return (
            scope == self.approved
            and hashlib.sha256(data).hexdigest() == scope.input_sha256
        )

    async def release(self, scope: Scope, proposal: bytes) -> bool:
        return (
            not self.revoked
            and scope == self.approved
            and proposal == self.expected
        )


class _Writer:
    def __init__(self) -> None:
        self.sent = bytearray()
        self.closed = False

    def write(self, data: bytes) -> None:
        self.sent.extend(data)

    async def drain(self) -> None:
        await asyncio.sleep(0)

    def close(self) -> None:
        self.closed = True


async def square(
    data: JsonValue, parameters: dict[str, JsonValue]
) -> dict[str, int]:
    """Synthetic package function installed only for the conformance test."""
    if not isinstance(data, dict) or parameters:
        raise ValueError
    value = data.get("value")
    if type(value) is not int:
        raise ValueError
    return {"square": value * value}


def _python_guest(scope: Scope) -> LocalWorkerSession:
    capability_id = scope.binding.capability_id
    registry = PluginRegistry.from_manifests(
        [
            {
                "id": "example",
                "version": "1.0.0",
                "capabilities": [
                    {
                        "id": capability_id,
                        "plugin_id": "example",
                        "plugin_version": "1.0.0",
                        "kind": "algorithm",
                        "targets": ["pipeline"],
                        "step_type": "algorithm",
                        "name": "Square",
                        "description": "Square an integer",
                        "parameters_schema": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": dict[str, JsonValue](),
                        },
                    }
                ],
                "bindings": {
                    capability_id: {
                        "proposal": "galadril_plugins.example.probe.square",
                        "proposal_schema": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {"square": {"type": "integer"}},
                            "required": ["square"],
                        },
                    }
                },
            }
        ]
    )
    guest = LocalWorkerSession(
        {
            scope.profile: lambda: ProposalWorker(
                registry, scope.binding, scope.entrypoint
            )
        }
    )
    return guest


class _PythonGuest(_Writer):
    def __init__(self, scope: Scope, reader: asyncio.StreamReader) -> None:
        super().__init__()
        self.guest = _python_guest(scope)
        self.reader = reader

    async def drain(self) -> None:
        sink = io.BytesIO()
        with patch.dict(
            sys.modules,
            {"galadril_plugins.example.probe": sys.modules[__name__]},
        ):
            await asyncio.to_thread(
                serve, io.BytesIO(self.sent), sink, self.guest.dispatch
            )
        self.sent.clear()
        self.reader.feed_data(sink.getvalue())

    def close(self) -> None:
        super().close()
        self.reader.feed_eof()


class _Snapshot:
    def __init__(self, value: bytes) -> None:
        self.value = value
        self.reads = 0
        self.substitute = False

    async def read(self, scope: Scope, offset: int, size: int) -> bytes:
        self.reads += 1
        if scope.tenant != "tenant_a":
            raise ValueError
        if self.substitute and self.reads == 3:
            return bytes(size)
        return self.value[offset : offset + size]


class _Quarantine:
    def __init__(self) -> None:
        self.staged = bytearray()

    async def stage(self, scope: Scope, offset: int, data: bytes) -> bool:
        if offset != len(self.staged) or scope.tenant != "tenant_a":
            return False
        self.staged.extend(data)
        return True


class QualificationTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_one_correlated_approved_result(self) -> None:
        scope = _scope()
        reader = asyncio.StreamReader()
        reader.feed_data(_REPLY)
        reader.feed_eof()
        writer = _Writer()
        session = QualificationSession(scope, reader, writer, _Authority(scope))
        self.assertEqual(await session.invoke(_DATA), {"square": 36})
        self.assertTrue(writer.closed)
        self.assertEqual(len(writer.sent.splitlines()), 4)
        self.assertNotIn(b"tenant_a", writer.sent)
        with self.assertRaises(QualificationDenied):
            await session.invoke(_DATA)

    async def test_real_python_and_javascript_proposals_agree(self) -> None:
        scope = _scope()
        if "TEST_SRCDIR" in os.environ:
            executable = [os.environ["SQUARE_GUEST"]]
        else:
            executable = [
                "node",
                str(Path(__file__).with_name("square_guest.mjs")),
            ]
        process = await asyncio.create_subprocess_exec(
            *executable,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            if process.stdout is None or process.stdin is None:
                self.fail("Missing fixture streams")
            authority = _Authority(scope)
            session = QualificationSession(
                scope, process.stdout, process.stdin, authority
            )
            result = await session.invoke(_DATA)
            self.assertEqual(await asyncio.wait_for(process.wait(), 5), 0)
            self.assertEqual(result, {"square": 36})
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

        reader = asyncio.StreamReader()
        guest = _PythonGuest(scope, reader)
        python = QualificationSession(scope, reader, guest, authority)
        self.assertEqual(result, await python.invoke(_DATA))

    async def test_binary_snapshot_rechecked_before_transmission(self) -> None:
        value = bytes.fromhex("000000000000f03f") * (2**17 + 1)
        artifact = Artifact(
            role="checkpoint",
            format="float64_le",
            size=len(value),
            sha256=hashlib.sha256(value).hexdigest(),
        )
        data = json.dumps({"artifact": artifact.model_dump()}).encode()
        scope = _scope().model_copy(
            update={
                "input_sha256": hashlib.sha256(data).hexdigest(),
                "artifact": artifact,
            }
        )
        for failure in ("none", "stale", "changed", "missing"):
            with self.subTest(failure=failure):
                reader = asyncio.StreamReader()
                reader.feed_data(_REPLY)
                reader.feed_eof()
                source = _Snapshot(
                    bytes(len(value)) if failure == "stale" else value
                )
                source.substitute = failure == "changed"
                private = _Writer()
                writer = _Writer()
                channel = (
                    None
                    if failure == "missing"
                    else ArtifactChannel(source, private)
                )
                session = QualificationSession(
                    scope, reader, writer, _Authority(scope), artifact=channel
                )
                if failure == "none":
                    self.assertEqual(await session.invoke(data), {"square": 36})
                    self.assertEqual(private.sent, value)
                    self.assertLess(len(writer.sent), 4096)
                else:
                    with self.assertRaises(QualificationDenied):
                        await session.invoke(data)
                    self.assertFalse(private.sent)
                self.assertTrue(writer.closed)
                self.assertTrue(private.closed or channel is None)

    async def test_scope_and_input_substitution_never_reach_guest(self) -> None:
        scope = _scope()
        for candidate, data in (
            (scope.model_copy(update={"tenant": "tenant_b"}), _DATA),
            (scope.model_copy(update={"generation": "stale"}), _DATA),
            (scope.model_copy(update={"deadline": 1.0}), _DATA),
            (
                scope.model_copy(
                    update={
                        "binding": scope.binding.model_copy(
                            update={"publication_sha256": "d" * 64}
                        )
                    }
                ),
                _DATA,
            ),
            (
                scope.model_copy(
                    update={
                        "binding": scope.binding.model_copy(
                            update={"artifact_sha256": "d" * 64}
                        )
                    }
                ),
                _DATA,
            ),
            (scope, b'{"value":7}'),
        ):
            reader = asyncio.StreamReader()
            reader.feed_eof()
            writer = _Writer()
            with self.assertRaises(QualificationDenied):
                await QualificationSession(
                    candidate, reader, writer, _Authority(scope)
                ).invoke(data)
            self.assertTrue(writer.closed)
            self.assertFalse(writer.sent)

    async def test_approval_and_acknowledgements_precede_disclosure(
        self,
    ) -> None:
        scope = _scope()
        for reply, revoke in ((b"", False), (_ACK % 1, False), (_REPLY, True)):
            reader = asyncio.StreamReader()
            reader.feed_data(reply)
            reader.feed_eof()
            writer = _Writer()
            authority = _Authority(scope)
            authority.revoke_before_execution = revoke
            with self.assertRaises(QualificationDenied):
                await QualificationSession(
                    scope, reader, writer, authority
                ).invoke(_DATA)
            self.assertNotIn(_DATA, writer.sent)
            self.assertNotIn(b"plugin_binding", writer.sent)

    async def test_closed_replies_and_revocation(self) -> None:
        scope = _scope()
        for reply in (
            _REPLY,
            _REPLY[:-1],
            _REPLY + b"x",
            _REPLY.replace(b'"id":3', b'"id":2'),
            _REPLY.replace(_RESULT, _ACK % 3),
            _REPLY.replace(b'"square":36', b'"square":37'),
            _REPLY.replace(b'"square":36', b'"square":1,"square":36'),
            _REPLY.replace(b'"square":36', b'"square":1e999'),
            _REPLY.replace(b'"square":36', b'"square":NaN'),
            _REPLY.replace(
                b'"type":"completed"', b'"type":"completed","unknown":1'
            ),
            _REPLY.replace(_RESULT, b" " * (1024 * 1024) + _RESULT),
        ):
            reader = asyncio.StreamReader(limit=1024 * 1024)
            reader.feed_data(reply)
            reader.feed_eof()
            writer = _Writer()
            authority = _Authority(scope)
            authority.revoked = reply == _REPLY
            with self.assertRaises(QualificationDenied):
                await QualificationSession(
                    scope, reader, writer, authority
                ).invoke(_DATA)
            self.assertTrue(writer.closed)

    async def test_cancellation_consumes_generation(self) -> None:
        scope = _scope()
        reader = asyncio.StreamReader()
        reader.feed_data(_ACK % 1 + _ACK % 2)
        writer = _Writer()
        session = QualificationSession(scope, reader, writer, _Authority(scope))
        pending = asyncio.create_task(session.invoke(_DATA))
        async with asyncio.timeout(5):
            while b"plugin_binding" not in writer.sent:
                await asyncio.sleep(0)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertTrue(writer.closed)
        with self.assertRaises(QualificationDenied):
            await session.invoke(_DATA)

    async def test_checkpoint_output_requires_exact_staged_bytes(self) -> None:
        value = bytes.fromhex("000000000000f03f") * (2**17 + 1)
        artifact = Artifact(
            role="checkpoint",
            format="float64_le",
            size=len(value),
            sha256=hashlib.sha256(value).hexdigest(),
        )
        descriptor = (
            b'{"artifact":' + artifact.model_dump_json().encode() + b"}"
        )
        reply = _REPLY.replace(b'{"square":36}', descriptor)
        for failure in (
            "none",
            "quota",
            "short",
            "extra",
            "invalid",
            "revoked",
            "foreign",
        ):
            with self.subTest(failure=failure):
                record = _scope().model_copy(
                    update={
                        "tenant": "tenant_b"
                        if failure == "foreign"
                        else "tenant_a",
                        "output": OutputLimit(
                            role="checkpoint",
                            format="float64_le",
                            max_bytes=len(value) - (failure == "quota"),
                        ),
                    }
                )
                reader = asyncio.StreamReader()
                reader.feed_data(reply)
                reader.feed_eof()
                source = asyncio.StreamReader()
                source.feed_data(
                    {
                        "short": value[:-1],
                        "extra": value + b"x",
                        "invalid": bytes(len(value)),
                    }.get(failure, value)
                )
                source.feed_eof()
                quarantine = _Quarantine()
                authority = _Authority(record)
                authority.expected = descriptor
                authority.revoked = failure == "revoked"
                session = QualificationSession(
                    record,
                    reader,
                    _Writer(),
                    authority,
                    output=OutputChannel(source, quarantine),
                )
                if failure == "none":
                    self.assertEqual(
                        await session.invoke(_DATA),
                        {"artifact": artifact.model_dump()},
                    )
                    self.assertEqual(quarantine.staged, value)
                else:
                    with self.assertRaises(QualificationDenied):
                        await session.invoke(_DATA)
                    if failure in ("quota", "foreign"):
                        self.assertFalse(quarantine.staged)

    async def test_unbound_artifact_claims_never_escape(self) -> None:
        record = b'{"artifact":{"sha256":"abc"}}'
        for incoming in (True, False):
            data = record if incoming else _DATA
            scope = _scope().model_copy(
                update={"input_sha256": hashlib.sha256(data).hexdigest()}
            )
            authority = _Authority(scope)
            reader = asyncio.StreamReader()
            if incoming:
                reader.feed_data(_REPLY)
            else:
                reader.feed_data(_REPLY.replace(b'{"square":36}', record))
                authority.expected = record
            reader.feed_eof()
            with self.assertRaises(QualificationDenied):
                await QualificationSession(
                    scope, reader, _Writer(), authority
                ).invoke(data)

    async def test_binary_transfer_yields_before_disclosure(self) -> None:
        value = bytes(1024 * 1024)
        artifact = Artifact(
            role="input",
            format="float64_le",
            size=len(value),
            sha256=hashlib.sha256(value).hexdigest(),
        )
        scope = _scope().model_copy(update={"artifact": artifact})
        private = _Writer()
        channel = ArtifactChannel(_Snapshot(value), private)
        pending = asyncio.create_task(channel.transfer(scope))
        await asyncio.sleep(0)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertFalse(private.sent)


if __name__ == "__main__":
    unittest.main()
