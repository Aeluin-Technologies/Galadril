"""Install a first profile with an authenticated HTTPS session and a separate Vault write."""

import argparse
import getpass
import http.client
import json
import ssl
import sys
from urllib.parse import urlsplit

from profiles import (
    add_remote_reranker,
    local_profile,
    remote_profile,
    snapshots,
)
from pydantic import BaseModel, JsonValue, SecretStr, TypeAdapter

_OBJECT = TypeAdapter(dict[str, JsonValue])


def gateway(origin: str) -> tuple[str, int]:
    """Accept an operator-selected HTTPS origin without credentials or URL suffixes."""
    url = urlsplit(origin)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
    ):
        raise ValueError("Invalid origin")
    return url.hostname, url.port or 443


class Session:
    """Open one TLS connection per operation. Never follow redirects."""

    def __init__(self, origin: str, token: SecretStr) -> None:
        self.address = gateway(origin)
        self.token = token

    def post(
        self, path: str, command: dict[str, object]
    ) -> dict[str, JsonValue]:
        """Do not surface untrusted response text on any error path."""
        client = http.client.HTTPSConnection(
            *self.address, context=ssl.create_default_context(), timeout=905
        )
        try:
            client.request(
                "POST",
                path,
                body=json.dumps(command).encode(),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + self.token.get_secret_value(),
                },
            )
            response = client.getresponse()
            if response.status != 200:
                raise ValueError("Request rejected")
            return _OBJECT.validate_json(response.read(2 * 1024 * 1024))
        finally:
            client.close()

    def graphql(
        self, query: str, field: str, variables: dict[str, object]
    ) -> dict[str, JsonValue]:
        """Return a parsed Registry envelope only after a successful operation."""
        body = self.post("/graphql", {"query": query, "variables": variables})
        data = body.get("data")
        if body.get("errors") or not isinstance(data, dict):
            raise ValueError("GraphQL failure")
        payload = data.get(field)
        if not isinstance(payload, str):
            raise ValueError("Missing receipt")
        return _OBJECT.validate_json(payload)


def install(
    session: Session,
    mode: str,
    endpoint: str | None,
    *,
    ranker: tuple[str, str] | None = None,
) -> None:
    """Bootstraps an empty profile only, preserving existing customer settings."""
    platform = mode == "platform"
    current = session.graphql(
        "query($p:Boolean!){modelProfile(platform:$p)}",
        "modelProfile",
        {"p": platform},
    )
    if current["profile"] is not None:
        raise ValueError("Existing profile")
    connections: list[dict[str, str]] = []
    if platform:
        profile = local_profile(snapshots())
    else:
        connection, profile = remote_profile(private_endpoint=endpoint)
        connections.append(connection)
        if ranker is not None:
            connections.append(
                add_remote_reranker(profile, ranker[0], model=ranker[1])
            )
    saved = session.graphql(
        """mutation($p:Boolean!,$profile:String!,$head:String){
    saveModelProfile(platform:$p,profile:$profile,expected:$head)}""",
        "saveModelProfile",
        {
            "p": platform,
            "profile": json.dumps(profile),
            "head": current["revision"],
        },
    )
    if not saved.get("revision") or saved.get("profile") is None:
        raise ValueError("Missing revision")
    print("Registry accepted the profile.")
    for connection in connections:
        value = SecretStr(
            getpass.getpass(f"{connection['provider']} bearer token: ")
        )
        receipt = session.post(
            "/model-credentials/v1",
            {
                "platform": False,
                "connection": connection,
                "secret": value.get_secret_value(),
            },
        )
        if (
            receipt.get("reference") != connection["credential"]
            or receipt.get("revision") != 1
        ):
            raise ValueError("Invalid Vault receipt")
        print("Credential registered.")


class Options(BaseModel):
    """Validated terminal arguments, excluding authentication material."""

    origin: str
    mode: str
    private_origin: str | None
    reranker_origin: str | None
    reranker_model: str | None


def main() -> int:
    """Require a private interactive terminal for both credentials."""
    parser = argparse.ArgumentParser()
    parser.add_argument("origin")
    parser.add_argument("mode", choices=("platform", "openai", "mistral"))
    parser.add_argument("--private-origin")
    parser.add_argument("--reranker-origin")
    parser.add_argument("--reranker-model")
    options = Options.model_validate(parser.parse_args(), from_attributes=True)
    try:
        if not sys.stdin.isatty() or (options.mode == "mistral") != (
            options.private_origin is not None
        ):
            return 2
        if options.private_origin:
            gateway(options.private_origin)
        ranker = None
        if (
            options.reranker_origin is not None
            or options.reranker_model is not None
        ):
            if (
                options.mode != "openai"
                or not options.reranker_model
                or not options.reranker_origin
            ):
                return 2
            gateway(options.reranker_origin)
            ranker = (
                options.reranker_origin.rstrip("/") + "/v1",
                options.reranker_model,
            )
        gateway(options.origin)
        session = Session(
            options.origin,
            SecretStr(getpass.getpass("Gateway session token: ")),
        )
        install(
            session,
            options.mode,
            options.private_origin.rstrip("/") + "/v1"
            if options.private_origin
            else None,
            ranker=ranker,
        )
    except (ValueError, KeyError, OSError, http.client.HTTPException, EOFError):
        print(
            "Enrollment stopped. Check the current profile and credential revision in Studio.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
