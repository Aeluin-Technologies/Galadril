"""Owner-reviewed association of a collected attachment with a Library file."""

from galadril_plugin_runtime.instances import GatewayInstances, InstanceRejected
from galadril_plugin_sdk.instances import Instance


async def associate_attachment(
    client: GatewayInstances,
    *,
    source: Instance,
    document_id: str,
    request_id: str,
) -> Instance:
    """Bind the matching file to the selected attachment revision.

    The caller selects an independently uploaded Library document. Raw
    storage keys and algorithm output cannot select a document or revision.

    Raises:
        InstanceRejected: The attachment, file or authorization is unavailable.
    """
    if (
        source.definition.ontology_id != "communication.mail"
        or source.definition.symbol != "Attachment"
    ):
        raise InstanceRejected("Attachment unavailable")
    return await client.associate_document(
        source=source,
        document_id=document_id,
        digest_field="sha256",
        request_id=request_id,
    )
