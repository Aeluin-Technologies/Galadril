"""Translate reviewed French enum values without selecting a target or writing data."""

from galadril_plugin_sdk.instances import DefinitionPin, InstanceBody

_PROCEEDING = {
    "degree": {
        "premier_degre": "original",
        "second_degre": "appellate",
        "hors_degre": "other",
    },
    "status": {
        "a_introduire": "planned",
        "en_cours": "pending",
        "terminee": "closed",
    },
}
_CODES: dict[tuple[str, str], dict[str, dict[str, str]]] = {
    ("law.socle", "Proceeding"): _PROCEEDING,
    ("law.administratif", "Proceeding"): _PROCEEDING,
    ("law.socle", "JudicialDecision"): {
        "kind": {
            "jugement": "judgment",
            "arret": "ruling",
            "ordonnance": "order",
            "avis": "opinion",
        }
    },
    ("law.ecritures", "Filing"): {
        "kind": {
            "requete": "application",
            "memoire_defense": "defence",
            "memoire_replique": "reply",
            "memoire_complementaire": "supplemental_submission",
            "observations": "observations",
            "note_delibere": "post_hearing_submission",
            "courrier": "correspondence",
            "autre": "other",
        }
    },
}


def translate_codes(source: DefinitionPin, body: InstanceBody) -> InstanceBody:
    """Prepare a fresh body for a 0.6.0 replacement from a reviewed 0.5.0 head.

    This mapping handles enum changes only. A mandate must be reviewed per
    proceeding. The host checks both pins, the revision and the full linked
    migration under current authority before committing any replacement.

    Raises:
        ValueError: The source or a supplied code has no reviewed mapping.
    """
    codes = _CODES.get((source.ontology_id, source.symbol))
    if source.kind != "entity" or source.module_version != "0.5.0" or not codes:
        raise ValueError("No reviewed translation for this source")
    fields = body.fields.copy()
    for name, mapping in codes.items():
        value = fields.get(name)
        if value is None and name != "kind":
            continue
        if not isinstance(value, str) or value not in mapping:
            raise ValueError("Unrecognized legacy code")
        fields[name] = mapping[value]
    return InstanceBody(
        fields=fields,
        roles=body.roles,
        documents=body.documents,
        assertions=body.assertions,
    )
