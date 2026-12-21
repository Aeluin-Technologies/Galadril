"""Public transition checks on a scripted tenant session."""

from unittest import IsolatedAsyncioTestCase, main

from science.models.publication import Review, deploy


async def _allow(request: Review) -> bool:
    return request.tenant == "tenant_a"


class _Session:
    tenant = "tenant_a"

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.version = 0
        self.override: dict[int, dict[str, object]] = {}

    async def execute(
        self, query: str, variables: dict[str, object]
    ) -> dict[str, object]:
        self.calls.append(query)
        if "saveGolOntology" in query:
            return {
                "saveGolOntology": {"summary": {"sourceRevision": "a" * 40}}
            }
        if "validateGolOntology" in query:
            return {"validateGolOntology": {"status": "valid"}}
        if "publishGolOntology" in query:
            return {
                "publishGolOntology": {
                    "sourceRevision": "a" * 40,
                    "generation": "g",
                }
            }
        old = f"{self.version:040d}"
        self.version += 1
        new = f"{self.version:040d}"
        if "createPipeline" in query:
            return {
                "createPipeline": {
                    "pipelineId": "observations",
                    "headRevisionId": new,
                }
            }
        if variables["head"] != old:
            raise ValueError("Stale head")
        if "bindGolOntology" in query:
            return {"bindGolOntology": new}
        return {
            "authorPipeline": {
                "pipelineId": "observations",
                "headRevisionId": new,
                "publishedRevisionId": f"{6:040d}"
                if self.version == 8
                else None,
                "lifecycle": {6: "approved", 7: "published", 8: "deployed"}[
                    self.version
                ],
                **self.override.get(self.version, {}),
            }
        }


class DeploymentTest(IsolatedAsyncioTestCase):
    async def test_separate_pins(self) -> None:
        client = _Session()
        result = await deploy(
            client, dataset="causrca", tenant="tenant_a", review=_allow
        )
        self.assertEqual(len(client.calls), 11)
        self.assertEqual(result.source_revision, "a" * 40)
        self.assertEqual(result.revision, f"{6:040d}")
        self.assertEqual(result.head, f"{8:040d}")

    async def test_invalid_transition_stops_before_next_write(self) -> None:
        for version in (6, 7, 8):
            for field, value in (
                ("lifecycle", "draft"),
                ("publishedRevisionId", f"{7:040d}"),
                ("headRevisionId", f"{version - 1:040d}"),
            ):
                with self.subTest(version=version, field=field):
                    client = _Session()
                    client.override[version] = {field: value}
                    with self.assertRaises(ValueError):
                        await deploy(
                            client,
                            dataset="rivers",
                            tenant="tenant_a",
                            review=_allow,
                        )
                    self.assertEqual(client.version, version)

    async def test_review_and_scope(self) -> None:
        client = _Session()
        with self.assertRaises(PermissionError):
            await deploy(
                client, dataset="rivers", tenant="tenant_b", review=_allow
            )
        self.assertEqual(client.calls, [])

        async def hold(request: Review) -> bool:
            return request.action != "activate"

        with self.assertRaises(PermissionError):
            await deploy(
                client, dataset="rivers", tenant="tenant_a", review=hold
            )
        self.assertEqual(len(client.calls), 2)


if __name__ == "__main__":
    main()
