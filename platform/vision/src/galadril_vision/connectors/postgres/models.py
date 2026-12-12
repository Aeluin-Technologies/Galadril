"""SQLAlchemy metadata used to provision and migrate Vision storage."""

from datetime import datetime

from geoalchemy2 import Geometry
from geoalchemy2.elements import WKBElement
from pgvector.sqlalchemy import Vector
from pydantic import JsonValue
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Constraint,
    DateTime,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIM = 1024


class Base(DeclarativeBase):
    """Share metadata and the supported table declarations across Vision."""

    __table_args__: tuple[Constraint | Index, ...]


class EntityState(Base):
    """Represents the state of an entity at a specific point in time."""

    __tablename__ = "entity_states"

    tenant_id: Mapped[str] = mapped_column(String, primary_key=True)
    entity_id: Mapped[str] = mapped_column(String, primary_key=True)
    event_id: Mapped[str] = mapped_column(String, primary_key=True)
    state_type: Mapped[str] = mapped_column(String)
    state_value: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    geom: Mapped[WKBElement | None] = mapped_column(
        Geometry("POINT", srid=4326, spatial_index=False),
        nullable=True,
    )
    event_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        primary_key=True,
    )
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("NOW()"),
    )

    __table_args__ = (
        Index(
            "idx_entity_states_tenant_entity_time",
            tenant_id,
            entity_id,
            event_time.desc(),
        ),
        Index(
            "idx_entity_states_geom",
            geom,
            postgresql_using="gist",
        ),
        Index(
            "idx_entity_states_name_trgm",
            text("(state_value->>'name') gin_trgm_ops"),
            postgresql_using="gin",
        ),
    )


class EskgEvent(Base):
    """Represents an event recorded within the event-driven knowledge graph."""

    __tablename__ = "eskg_events"

    tenant_id: Mapped[str] = mapped_column(String, primary_key=True)
    event_id: Mapped[str] = mapped_column(String, primary_key=True)
    event_type: Mapped[str] = mapped_column(String)
    event_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        primary_key=True,
    )
    properties: Mapped[dict[str, JsonValue]] = mapped_column(
        JSONB,
        server_default=text("'{}'::jsonb"),
    )
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("NOW()"),
    )

    __table_args__ = (
        Index(
            "idx_eskg_document_evidence",
            text("(properties->'document_evidence') jsonb_path_ops"),
            postgresql_using="gin",
        ),
        Index(
            "idx_eskg_events_tenant_type_time",
            tenant_id,
            event_type,
            event_time.desc(),
        ),
    )


class CausalRun(Base):
    """Tracks the execution and results of causal analysis runs."""

    __tablename__ = "causal_runs"

    tenant_id: Mapped[str] = mapped_column(String, primary_key=True)
    cache_key: Mapped[str] = mapped_column(
        String,
        primary_key=True,
    )
    target: Mapped[str] = mapped_column(String)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("NOW()"),
    )
    status: Mapped[str] = mapped_column(String)
    result_summary: Mapped[dict[str, JsonValue]] = mapped_column(
        JSONB,
        server_default=text("'{}'::jsonb"),
    )

    __table_args__ = (
        Index(
            "idx_causal_runs_window",
            tenant_id,
            window_start.desc(),
            window_end.desc(),
        ),
        Index(
            "idx_causal_runs_target",
            tenant_id,
            target,
            created_at.desc(),
        ),
    )


class PipelineExecution(Base):
    """Stores idempotent command claims and durable step results."""

    __tablename__ = "pipeline_executions"

    idempotency_key: Mapped[str] = mapped_column(String, primary_key=True)
    command_id: Mapped[str] = mapped_column(String, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String, nullable=False)
    tenant_id: Mapped[str] = mapped_column(String, nullable=False)
    pipeline: Mapped[str] = mapped_column(String, nullable=False)
    step: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    lease_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    result: Mapped[dict[str, JsonValue] | None] = mapped_column(
        JSONB, nullable=True
    )
    error: Mapped[str | None] = mapped_column(String(4096), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("NOW()"),
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'completed', 'failed')",
            name="ck_pipeline_executions_status",
        ),
        Index(
            "idx_pipeline_executions_correlation",
            tenant_id,
            correlation_id,
        ),
        Index(
            "idx_pipeline_executions_lease",
            status,
            lease_expires_at,
        ),
    )


class AuthzOutbox(Base):
    """Outbox pattern implementation for propagating authorization tuples.

    Acts as a persistent transactional queue storing access control updates
    that need to be synchronized with remote authorization services reliably.
    """

    __tablename__ = "authz_outbox"

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    tenant_id: Mapped[str] = mapped_column(String)
    object_id: Mapped[str] = mapped_column(String)
    tuples_json: Mapped[list[JsonValue]] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(
        Integer,
        server_default=text("0"),
    )
    next_retry_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("NOW()"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("NOW()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("NOW()"),
    )

    __table_args__ = (
        CheckConstraint(
            "tenant_id <> ''",
            name="ck_authz_outbox_tenant_nonempty",
        ),
        CheckConstraint(
            "object_id <> ''",
            name="ck_authz_outbox_object_nonempty",
        ),
        CheckConstraint(
            "jsonb_typeof(tuples_json) = 'array'",
            name="ck_authz_outbox_tuples_array",
        ),
        Index(
            "ux_authz_outbox_tenant_object",
            tenant_id,
            object_id,
            unique=True,
        ),
        Index(
            "idx_authz_outbox_retry",
            next_retry_at.asc(),
        ),
    )


class EntityEmbedding(Base):
    """Stores vector embeddings for entities to support semantic search.

    Keeps dense vector weights aligned with timeseries records to facilitate high-speed
    approximate nearest neighbor queries via specialised vector indexing methods.
    """

    __tablename__ = "entity_embeddings"

    tenant_id: Mapped[str] = mapped_column(
        String,
        primary_key=True,
    )
    id: Mapped[str] = mapped_column(
        String,
        primary_key=True,
    )
    entity_id: Mapped[str] = mapped_column(String)
    modality: Mapped[str] = mapped_column(String)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    embedding_profile: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        primary_key=True,
        server_default=text("NOW()"),
    )
    metadata_: Mapped[dict[str, JsonValue]] = mapped_column(
        "metadata",
        JSONB,
        server_default=text("'{}'::jsonb"),
    )

    __table_args__ = (
        CheckConstraint(
            "embedding_profile IS NULL OR ("
            "embedding_profile ~ '^[0-9a-f]{64}$' AND "
            "(metadata->'gol_value'->>'embedding_profile') "
            "IS NOT DISTINCT FROM embedding_profile)",
            name="ck_entity_embeddings_profile",
        ),
        Index(
            "ux_entity_embeddings_profile_identity",
            tenant_id,
            id,
            unique=True,
            postgresql_where=text("embedding_profile IS NOT NULL"),
        ),
        Index(
            "idx_entity_embeddings_profile",
            tenant_id,
            embedding_profile,
            modality,
            postgresql_where=text("embedding_profile IS NOT NULL"),
        ),
        Index(
            "idx_entity_embeddings_tenant_time",
            tenant_id,
            created_at.desc(),
        ),
        Index(
            "idx_entity_embeddings_tenant_entity_time",
            tenant_id,
            entity_id,
            created_at.desc(),
        ),
        Index(
            "idx_entity_embeddings_tenant_modality_time",
            tenant_id,
            modality,
            created_at.desc(),
        ),
    )


class IdentityPrototype(Base):
    """Committed LI-ESKG candidate available before graph sink completion."""

    __tablename__ = "identity_prototypes"

    tenant_id: Mapped[str] = mapped_column(String, primary_key=True)
    entity_id: Mapped[str] = mapped_column(String, primary_key=True)
    licorne_identity_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    modality: Mapped[str] = mapped_column(String, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    observation_key: Mapped[str] = mapped_column(String, nullable=False)
    gol_value: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    gol_receipt: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("NOW()")
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "licorne_identity_id",
            name="ux_identity_prototypes_tenant_licorne_id",
        ),
        Index(
            "idx_identity_prototypes_tenant_modality",
            tenant_id,
            modality,
        ),
    )


class IdentityLink(Base):
    """Maps tenant-scoped PostgreSQL entity IDs to LI-ESKG identity IDs."""

    __tablename__ = "identity_links"

    tenant_id: Mapped[str] = mapped_column(String, primary_key=True)
    entity_id: Mapped[str] = mapped_column(String, primary_key=True)
    licorne_identity_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    licorne_version: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("NOW()")
    )

    __table_args__ = (
        CheckConstraint(
            "licorne_identity_id >= 0",
            name="ck_identity_links_licorne_id_nonnegative",
        ),
        UniqueConstraint(
            "tenant_id",
            "licorne_identity_id",
            name="ux_identity_links_tenant_licorne_id",
        ),
        Index(
            "idx_identity_links_tenant_entity",
            tenant_id,
            entity_id,
        ),
    )
