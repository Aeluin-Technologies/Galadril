//! PostgreSQL adapter for versioned tenant conversations and messages.

use std::collections::HashMap;

use anyhow::{Context, Result, bail};
use sqlx::types::time::OffsetDateTime;
use sqlx::{FromRow, Postgres, Transaction};

use crate::adapters::outbound::database::connection::Database;
use crate::application::ports::conversation_store::{
    AttachmentKind, Conversation, ConversationMessage, ConversationStore,
    EvidenceSource, GenerationEvent, MessageAttachment, MessageRole,
    MessageStatus, NewConversation, NewConversationMessage,
};

#[derive(FromRow)]
struct ConversationRow {
    conversation_id: String,
    owner_id: String,
    title: String,
    revision: i64,
    active_generation_id: Option<String>,
    created_at: OffsetDateTime,
    updated_at: OffsetDateTime,
    deleted_at: Option<OffsetDateTime>,
}

#[derive(FromRow)]
struct GenerationEventRow {
    sequence: i32,
    kind: String,
    content: String,
}

#[derive(FromRow)]
struct MessageRow {
    message_id: String,
    role: String,
    content: String,
    model_alias: Option<String>,
    status: String,
    revision: i64,
    created_by: String,
    created_at: OffsetDateTime,
    updated_at: OffsetDateTime,
    deleted_at: Option<OffsetDateTime>,
    evidence: Option<serde_json::Value>,
}

#[derive(FromRow)]
struct AttachmentRow {
    message_id: String,
    object_key: String,
    kind: String,
    file_name: Option<String>,
    content_type: Option<String>,
    size_bytes: Option<i64>,
}

/// SQL-backed conversation store whose every operation opens an RLS
/// transaction.
pub struct PgConversationStore {
    database: Database,
}

impl PgConversationStore {
    /// Serializes sequence allocation with the reserved conversation row.
    async fn append_event(
        transaction: &mut Transaction<'static, Postgres>,
        tenant_id: &str,
        conversation_id: &str,
        generation_id: &str,
        kind: &str,
        content: &str,
    ) -> Result<()> {
        let active: bool = sqlx::query_scalar("SELECT EXISTS(SELECT 1 FROM conversations WHERE tenant_id = $1 AND conversation_id = $2 AND active_generation_id = $3 FOR UPDATE)")
            .bind(tenant_id).bind(conversation_id).bind(generation_id).fetch_one(&mut **transaction).await?;
        anyhow::ensure!(active, "Generation is no longer active");
        let sequence: i32 = sqlx::query_scalar("UPDATE conversation_messages SET generation_sequence = generation_sequence + 1 WHERE tenant_id = $1 AND conversation_id = $2 AND message_id = $3 RETURNING generation_sequence")
            .bind(tenant_id).bind(conversation_id).bind(generation_id).fetch_one(&mut **transaction).await?;
        sqlx::query("INSERT INTO conversation_generation_events (tenant_id, conversation_id, generation_id, sequence, kind, content) VALUES ($1, $2, $3, $4, $5, $6)")
            .bind(tenant_id).bind(conversation_id).bind(generation_id).bind(sequence).bind(kind).bind(content).execute(&mut **transaction).await?;
        Ok(())
    }

    /// Creates a store over the shared, security-verified connection pool.
    pub fn new(database: Database) -> Self {
        Self { database }
    }

    /// Converts PostgreSQL timestamps without truncating before milliseconds.
    fn to_ms(value: OffsetDateTime) -> i64 {
        let seconds = value.unix_timestamp();
        let millis = i64::from(value.millisecond());
        let round_toward_zero =
            seconds < 0 && !value.nanosecond().is_multiple_of(1_000_000);
        seconds * 1_000 + millis + i64::from(round_toward_zero)
    }

    /// Maps one database conversation row into the application projection.
    fn map_conversation(row: ConversationRow) -> Conversation {
        Conversation {
            conversation_id: row.conversation_id,
            owner_id: row.owner_id,
            title: row.title,
            revision: row.revision,
            active_generation_id: row.active_generation_id,
            messages: Vec::new(),
            created_at_ms: Self::to_ms(row.created_at),
            updated_at_ms: Self::to_ms(row.updated_at),
            deleted_at_ms: row.deleted_at.map(Self::to_ms),
        }
    }

    /// Maps one database message and its already grouped attachments.
    fn map_message(
        row: MessageRow,
        attachments: Vec<MessageAttachment>,
    ) -> Result<ConversationMessage> {
        Ok(ConversationMessage {
            message_id: row.message_id,
            role: MessageRole::parse(&row.role)?,
            content: row.content,
            model_alias: row.model_alias,
            status: MessageStatus::parse(&row.status)?,
            revision: row.revision,
            created_by: row.created_by,
            attachments,
            created_at_ms: Self::to_ms(row.created_at),
            updated_at_ms: Self::to_ms(row.updated_at),
            deleted_at_ms: row.deleted_at.map(Self::to_ms),
            evidence: row
                .evidence
                .map(serde_json::from_value)
                .transpose()
                .context("Invalid conversation evidence")?,
        })
    }

    /// Inserts attachment references inside the caller's existing transaction.
    async fn insert_attachments(
        transaction: &mut Transaction<'static, Postgres>,
        tenant_id: &str,
        conversation_id: &str,
        message_id: &str,
        attachments: &[MessageAttachment],
    ) -> Result<()> {
        for attachment in attachments {
            sqlx::query(
                r#"
                INSERT INTO conversation_message_attachments (
                    tenant_id, conversation_id, message_id, object_key, kind,
                    file_name, content_type, size_bytes
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                "#,
            )
            .bind(tenant_id)
            .bind(conversation_id)
            .bind(message_id)
            .bind(&attachment.object_key)
            .bind(attachment.kind.as_str())
            .bind(&attachment.file_name)
            .bind(&attachment.content_type)
            .bind(attachment.size_bytes)
            .execute(&mut **transaction)
            .await
            .context("Failed to persist conversation attachment")?;
        }
        Ok(())
    }

    /// Appends the current message state to immutable revision history.
    async fn append_message_revision(
        transaction: &mut Transaction<'static, Postgres>,
        tenant_id: &str,
        conversation_id: &str,
        message_id: &str,
        changed_by: &str,
    ) -> Result<()> {
        let inserted = sqlx::query(
            r#"
            INSERT INTO conversation_message_revisions (
                tenant_id, conversation_id, message_id, revision, content,
                status, attachments, deleted_at, changed_by
            )
            SELECT message.tenant_id, message.conversation_id,
                   message.message_id, message.revision, message.content,
                   message.status,
                   COALESCE((
                       SELECT jsonb_agg(jsonb_build_object(
                           'object_key', attachment.object_key,
                           'kind', attachment.kind,
                           'file_name', attachment.file_name,
                           'content_type', attachment.content_type,
                           'size_bytes', attachment.size_bytes
                       ) ORDER BY attachment.object_key)
                       FROM conversation_message_attachments AS attachment
                       WHERE attachment.tenant_id = message.tenant_id
                         AND attachment.conversation_id = message.conversation_id
                         AND attachment.message_id = message.message_id
                   ), '[]'::jsonb),
                   message.deleted_at, $4
            FROM conversation_messages AS message
            WHERE message.tenant_id = $1
              AND message.conversation_id = $2
              AND message.message_id = $3
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(message_id)
        .bind(changed_by)
        .execute(&mut **transaction)
        .await
        .context("Failed to append immutable message revision")?;
        if inserted.rows_affected() != 1 {
            bail!("Conversation message is unavailable");
        }
        Ok(())
    }

    /// Loads all attachment rows for a conversation in one bounded query.
    async fn load_attachments(
        transaction: &mut Transaction<'static, Postgres>,
        tenant_id: &str,
        conversation_id: &str,
        message_ids: &[&str],
    ) -> Result<HashMap<String, Vec<MessageAttachment>>> {
        let rows = sqlx::query_as::<_, AttachmentRow>(
            r#"
            SELECT message_id, object_key, kind, file_name, content_type,
                   size_bytes
            FROM conversation_message_attachments
            WHERE tenant_id = $1 AND conversation_id = $2
              AND message_id = ANY($3)
            ORDER BY message_id, object_key
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(message_ids)
        .fetch_all(&mut **transaction)
        .await
        .context("Failed to load conversation attachments")?;
        let mut grouped = HashMap::new();
        for row in rows {
            grouped.entry(row.message_id).or_insert_with(Vec::new).push(
                MessageAttachment {
                    object_key: row.object_key,
                    kind: AttachmentKind::parse(&row.kind)?,
                    file_name: row.file_name,
                    content_type: row.content_type,
                    size_bytes: row.size_bytes,
                },
            );
        }
        Ok(grouped)
    }

    /// Loads one conversation within a transaction that already has RLS
    /// context.
    async fn load_conversation(
        transaction: &mut Transaction<'static, Postgres>,
        tenant_id: &str,
        conversation_id: &str,
        include_deleted_messages: bool,
        history_actor: Option<&str>,
    ) -> Result<Option<Conversation>> {
        let row = sqlx::query_as::<_, ConversationRow>(
            r#"
            SELECT conversation_id, owner_id, title, revision,
                   active_generation_id, created_at, updated_at, deleted_at
            FROM conversations
            WHERE tenant_id = $1 AND conversation_id = $2
              AND deleted_at IS NULL
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .fetch_optional(&mut **transaction)
        .await
        .context("Failed to load conversation")?;
        let Some(row) = row else {
            return Ok(None);
        };

        let message_rows = sqlx::query_as::<_, MessageRow>(
            r#"
            SELECT message.message_id, message.role, message.content, message.model_alias, message.status, message.revision,
                   message.created_by, message.created_at, message.updated_at, message.deleted_at,
                   CASE WHEN message.role = 'assistant' THEN source.evidence_sources ELSE message.evidence_sources END AS evidence
            FROM conversation_messages AS message
            LEFT JOIN conversation_messages AS source
              ON source.tenant_id = message.tenant_id AND source.conversation_id = message.conversation_id
             AND source.message_id = message.source_generation_id
            WHERE message.tenant_id = $1 AND message.conversation_id = $2
              AND ($3 OR message.deleted_at IS NULL)
              AND ($4::text IS NULL OR message.created_by = $4)
            ORDER BY message.created_at DESC, message.message_id DESC
            LIMIT $5
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(include_deleted_messages)
        .bind(history_actor)
        .bind(if history_actor.is_some() { 65_i64 } else { i64::MAX })
        .fetch_all(&mut **transaction)
        .await
        .context("Failed to load conversation messages")?;
        let message_ids = message_rows
            .iter()
            .map(|message| message.message_id.as_str())
            .collect::<Vec<_>>();
        let mut attachments = Self::load_attachments(
            transaction,
            tenant_id,
            conversation_id,
            &message_ids,
        )
        .await?;
        let mut conversation = Self::map_conversation(row);
        conversation.messages.reserve(message_rows.len());
        for message in message_rows.into_iter().rev() {
            let message_attachments =
                attachments.remove(&message.message_id).unwrap_or_default();
            conversation
                .messages
                .push(Self::map_message(message, message_attachments)?);
        }
        Ok(Some(conversation))
    }

    /// Inserts one message and its initial immutable revision.
    async fn insert_message(
        transaction: &mut Transaction<'static, Postgres>,
        tenant_id: &str,
        conversation_id: &str,
        message: &NewConversationMessage<'_>,
    ) -> Result<()> {
        sqlx::query(
            r#"
            INSERT INTO conversation_messages (
                tenant_id, conversation_id, message_id, role, content,
                model_alias, status, created_by
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(message.message_id)
        .bind(message.role.as_str())
        .bind(message.content)
        .bind(message.model_alias)
        .bind(message.status.as_str())
        .bind(message.created_by)
        .execute(&mut **transaction)
        .await
        .context("Failed to insert conversation message")?;
        Self::insert_attachments(
            transaction,
            tenant_id,
            conversation_id,
            message.message_id,
            message.attachments,
        )
        .await?;
        Self::append_message_revision(
            transaction,
            tenant_id,
            conversation_id,
            message.message_id,
            message.created_by,
        )
        .await
    }
}

#[async_trait::async_trait]
impl ConversationStore for PgConversationStore {
    async fn record_generation_evidence(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        generation_id: &str,
        sources: &[EvidenceSource],
    ) -> Result<()> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        let recorded = sqlx::query("UPDATE conversation_messages AS message SET evidence_sources = (SELECT COALESCE(jsonb_agg(DISTINCT source), '[]'::jsonb) FROM jsonb_array_elements(message.evidence_sources || $4::jsonb) AS source) FROM conversations AS conversation WHERE message.tenant_id = $1 AND message.conversation_id = $2 AND message.message_id = $3 AND message.status = 'pending' AND conversation.tenant_id = message.tenant_id AND conversation.conversation_id = message.conversation_id AND conversation.active_generation_id = message.message_id")
            .bind(tenant_id).bind(conversation_id).bind(generation_id).bind(serde_json::to_value(sources)?).execute(&mut *transaction).await?;
        anyhow::ensure!(
            recorded.rows_affected() == 1,
            "Generation evidence is no longer writable"
        );
        transaction.commit().await?;
        Ok(())
    }

    async fn append_generation_content(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        generation_id: &str,
        content: &str,
    ) -> Result<()> {
        anyhow::ensure!(
            !content.is_empty() && content.len() <= 65536,
            "Invalid generation batch"
        );
        let mut transaction = self.database.tenant(tenant_id).await?;
        Self::append_event(
            &mut transaction,
            tenant_id,
            conversation_id,
            generation_id,
            "content",
            content,
        )
        .await?;
        transaction.commit().await?;
        Ok(())
    }

    async fn generation_evidence(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        generation_id: &str,
        actor_id: &str,
    ) -> Result<Option<Vec<EvidenceSource>>> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        let evidence =
            sqlx::query_scalar::<_, sqlx::types::Json<Vec<EvidenceSource>>>(
                "SELECT message.evidence_sources
             FROM conversation_messages message
             JOIN conversations conversation USING (tenant_id, conversation_id)
             WHERE message.tenant_id=$1 AND message.conversation_id=$2
               AND message.message_id=$3 AND message.created_by=$4
               AND message.role='user' AND message.deleted_at IS NULL
               AND conversation.deleted_at IS NULL
               AND message.evidence_sources IS NOT NULL",
            )
            .bind(tenant_id)
            .bind(conversation_id)
            .bind(generation_id)
            .bind(actor_id)
            .fetch_optional(&mut *transaction)
            .await
            .context("Failed to load generation evidence")?;
        transaction.commit().await?;
        Ok(evidence.map(|evidence| evidence.0))
    }

    /// Replays an exclusive cursor on the generation's immutable event key.
    async fn generation_events(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        generation_id: &str,
        after: i32,
        limit: usize,
    ) -> Result<Vec<GenerationEvent>> {
        anyhow::ensure!(
            after >= 0 && (1..=64).contains(&limit),
            "Invalid replay bounds"
        );
        let mut transaction = self.database.tenant(tenant_id).await?;
        let events = sqlx::query_as::<_, GenerationEventRow>(
            r#"
            SELECT sequence, kind, content
            FROM conversation_generation_events
            WHERE tenant_id = $1 AND conversation_id = $2 AND generation_id = $3
              AND sequence > $4
            ORDER BY sequence
            LIMIT $5
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(generation_id)
        .bind(after)
        .bind(i64::try_from(limit)?)
        .fetch_all(&mut *transaction)
        .await
        .context("Failed to replay conversation generation events")?;
        transaction.commit().await?;
        Ok(events
            .into_iter()
            .map(|event| GenerationEvent {
                sequence: event.sequence,
                kind: event.kind,
                content: event.content,
            })
            .collect())
    }

    /// Creates a new active conversation.
    async fn create_conversation(
        &self,
        tenant_id: &str,
        conversation: &NewConversation<'_>,
    ) -> Result<Conversation> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        let row = sqlx::query_as::<_, ConversationRow>(
            r#"
            INSERT INTO conversations (
                tenant_id, conversation_id, owner_id, title
            ) VALUES ($1, $2, $3, $4)
            RETURNING conversation_id, owner_id, title, revision,
                      active_generation_id, created_at, updated_at, deleted_at
            "#,
        )
        .bind(tenant_id)
        .bind(conversation.conversation_id)
        .bind(conversation.owner_id)
        .bind(conversation.title)
        .fetch_one(&mut *transaction)
        .await
        .context("Failed to create conversation")?;
        transaction
            .commit()
            .await
            .context("Failed to commit conversation creation")?;
        Ok(Self::map_conversation(row))
    }

    /// Lists current conversations without deleted rows.
    async fn list_conversations(
        &self,
        tenant_id: &str,
        limit: usize,
    ) -> Result<Vec<Conversation>> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        let rows = sqlx::query_as::<_, ConversationRow>(
            r#"
            SELECT conversation_id, owner_id, title, revision,
                   active_generation_id, created_at, updated_at, deleted_at
            FROM conversations
            WHERE tenant_id = $1 AND deleted_at IS NULL
            ORDER BY updated_at DESC, conversation_id
            LIMIT $2
            "#,
        )
        .bind(tenant_id)
        .bind(i64::try_from(limit).context("Conversation limit overflow")?)
        .fetch_all(&mut *transaction)
        .await
        .context("Failed to list conversations")?;
        transaction
            .commit()
            .await
            .context("Failed to commit conversation list")?;
        Ok(rows.into_iter().map(Self::map_conversation).collect())
    }

    /// Loads one current conversation and its current messages.
    async fn get_conversation(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        include_deleted_messages: bool,
    ) -> Result<Option<Conversation>> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        let conversation = Self::load_conversation(
            &mut transaction,
            tenant_id,
            conversation_id,
            include_deleted_messages,
            None,
        )
        .await?;
        transaction
            .commit()
            .await
            .context("Failed to commit conversation read")?;
        Ok(conversation)
    }

    /// Changes a title only when the expected revision still matches.
    async fn update_conversation(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        expected_revision: i64,
        title: &str,
    ) -> Result<Conversation> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        let row = sqlx::query_as::<_, ConversationRow>(
            r#"
            UPDATE conversations
            SET title = $4, revision = revision + 1, updated_at = NOW()
            WHERE tenant_id = $1 AND conversation_id = $2
              AND revision = $3 AND deleted_at IS NULL
              AND active_generation_id IS NULL
            RETURNING conversation_id, owner_id, title, revision,
                      active_generation_id, created_at, updated_at, deleted_at
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(expected_revision)
        .bind(title)
        .fetch_optional(&mut *transaction)
        .await
        .context("Failed to update conversation")?
        .context("Conversation revision changed or generation is active")?;
        transaction
            .commit()
            .await
            .context("Failed to commit conversation update")?;
        Ok(Self::map_conversation(row))
    }

    /// Soft-deletes a conversation without erasing message history.
    async fn delete_conversation(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        expected_revision: i64,
    ) -> Result<()> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        let result = sqlx::query(
            r#"
            UPDATE conversations
            SET deleted_at = NOW(), revision = revision + 1, updated_at = NOW()
            WHERE tenant_id = $1 AND conversation_id = $2
              AND revision = $3 AND deleted_at IS NULL
              AND active_generation_id IS NULL
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(expected_revision)
        .execute(&mut *transaction)
        .await
        .context("Failed to delete conversation")?;
        if result.rows_affected() != 1 {
            bail!("Conversation revision changed or generation is active");
        }
        transaction
            .commit()
            .await
            .context("Failed to commit conversation deletion")
    }

    /// Inserts a current message and its attachment references atomically.
    async fn create_message(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        message: &NewConversationMessage<'_>,
    ) -> Result<ConversationMessage> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        let available: bool = sqlx::query_scalar(
            r#"
            SELECT EXISTS(
                SELECT 1 FROM conversations
                WHERE tenant_id = $1 AND conversation_id = $2
                  AND deleted_at IS NULL AND active_generation_id IS NULL
                FOR UPDATE
            )
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .fetch_one(&mut *transaction)
        .await
        .context("Failed to lock conversation")?;
        if !available {
            bail!("Conversation is unavailable or generation is active");
        }
        Self::insert_message(
            &mut transaction,
            tenant_id,
            conversation_id,
            message,
        )
        .await?;
        sqlx::query(
            r#"
            UPDATE conversations
            SET revision = revision + 1, updated_at = NOW()
            WHERE tenant_id = $1 AND conversation_id = $2
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .execute(&mut *transaction)
        .await?;
        let conversation = Self::load_conversation(
            &mut transaction,
            tenant_id,
            conversation_id,
            false,
            None,
        )
        .await?
        .context("Conversation disappeared during message creation")?;
        let created = conversation
            .messages
            .into_iter()
            .find(|candidate| candidate.message_id == message.message_id)
            .context("Created message is unavailable")?;
        transaction
            .commit()
            .await
            .context("Failed to commit message creation")?;
        Ok(created)
    }

    /// Replaces editable user content while preserving the previous revision.
    async fn update_message(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        message_id: &str,
        expected_revision: i64,
        content: &str,
        attachments: &[MessageAttachment],
        changed_by: &str,
    ) -> Result<ConversationMessage> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        let updated = sqlx::query(
            r#"
            UPDATE conversation_messages AS message
            SET content = $5, revision = message.revision + 1,
                updated_at = NOW()
            FROM conversations AS conversation
            WHERE message.tenant_id = $1
              AND message.conversation_id = $2
              AND message.message_id = $3
              AND message.revision = $4
              AND message.role = 'user'
              AND message.created_by = $6
              AND message.deleted_at IS NULL
              AND conversation.tenant_id = message.tenant_id
              AND conversation.conversation_id = message.conversation_id
              AND conversation.deleted_at IS NULL
              AND conversation.active_generation_id IS NULL
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(message_id)
        .bind(expected_revision)
        .bind(content)
        .bind(changed_by)
        .execute(&mut *transaction)
        .await
        .context("Failed to update message")?;
        if updated.rows_affected() != 1 {
            bail!(
                "Message revision changed, is not editable, or generation is active"
            );
        }
        sqlx::query(
            r#"
            DELETE FROM conversation_message_attachments
            WHERE tenant_id = $1 AND conversation_id = $2 AND message_id = $3
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(message_id)
        .execute(&mut *transaction)
        .await?;
        Self::insert_attachments(
            &mut transaction,
            tenant_id,
            conversation_id,
            message_id,
            attachments,
        )
        .await?;
        Self::append_message_revision(
            &mut transaction,
            tenant_id,
            conversation_id,
            message_id,
            changed_by,
        )
        .await?;
        sqlx::query(
            r#"
            UPDATE conversations
            SET revision = revision + 1, updated_at = NOW()
            WHERE tenant_id = $1 AND conversation_id = $2
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .execute(&mut *transaction)
        .await?;
        let conversation = Self::load_conversation(
            &mut transaction,
            tenant_id,
            conversation_id,
            false,
            None,
        )
        .await?
        .context("Conversation disappeared during message update")?;
        let result = conversation
            .messages
            .into_iter()
            .find(|candidate| candidate.message_id == message_id)
            .context("Updated message is unavailable")?;
        transaction.commit().await?;
        Ok(result)
    }

    /// Soft-deletes an editable message while preserving its prior revision.
    async fn delete_message(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        message_id: &str,
        expected_revision: i64,
        changed_by: &str,
    ) -> Result<()> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        let deleted = sqlx::query(
            r#"
            UPDATE conversation_messages AS message
            SET deleted_at = NOW(), revision = message.revision + 1,
                updated_at = NOW()
            FROM conversations AS conversation
            WHERE message.tenant_id = $1
              AND message.conversation_id = $2
              AND message.message_id = $3
              AND message.revision = $4
              AND message.role = 'user'
              AND message.created_by = $5
              AND message.deleted_at IS NULL
              AND conversation.tenant_id = message.tenant_id
              AND conversation.conversation_id = message.conversation_id
              AND conversation.deleted_at IS NULL
              AND conversation.active_generation_id IS NULL
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(message_id)
        .bind(expected_revision)
        .bind(changed_by)
        .execute(&mut *transaction)
        .await
        .context("Failed to delete message")?;
        if deleted.rows_affected() != 1 {
            bail!(
                "Message revision changed, is not editable, or generation is active"
            );
        }
        Self::append_message_revision(
            &mut transaction,
            tenant_id,
            conversation_id,
            message_id,
            changed_by,
        )
        .await?;
        sqlx::query(
            r#"
            UPDATE conversations
            SET revision = revision + 1, updated_at = NOW()
            WHERE tenant_id = $1 AND conversation_id = $2
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .execute(&mut *transaction)
        .await?;
        transaction
            .commit()
            .await
            .context("Failed to commit message deletion")
    }

    /// Reserves one conversation generation and inserts its user message.
    async fn begin_generation(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        generation_id: &str,
        message: &NewConversationMessage<'_>,
    ) -> Result<Conversation> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        let reserved = sqlx::query(
            r#"
            UPDATE conversations
            SET active_generation_id = $3, revision = revision + 1,
                updated_at = NOW()
            WHERE tenant_id = $1 AND conversation_id = $2
              AND active_generation_id IS NULL AND deleted_at IS NULL
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(generation_id)
        .execute(&mut *transaction)
        .await
        .context("Failed to reserve conversation generation")?;
        if reserved.rows_affected() != 1 {
            bail!("Conversation is unavailable or already generating");
        }
        Self::insert_message(
            &mut transaction,
            tenant_id,
            conversation_id,
            message,
        )
        .await?;
        let conversation = Self::load_conversation(
            &mut transaction,
            tenant_id,
            conversation_id,
            false,
            Some(message.created_by),
        )
        .await?
        .context("Reserved conversation is unavailable")?;
        transaction
            .commit()
            .await
            .context("Failed to commit generation reservation")?;
        Ok(conversation)
    }

    /// Persists an assistant answer and releases the generation reservation.
    async fn complete_generation(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        generation_id: &str,
        message: &NewConversationMessage<'_>,
    ) -> Result<()> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        Self::append_event(
            &mut transaction,
            tenant_id,
            conversation_id,
            generation_id,
            "completed",
            "",
        )
        .await?;
        Self::insert_message(
            &mut transaction,
            tenant_id,
            conversation_id,
            message,
        )
        .await?;
        sqlx::query("UPDATE conversation_messages SET source_generation_id = $4 WHERE tenant_id = $1 AND conversation_id = $2 AND message_id = $3")
            .bind(tenant_id).bind(conversation_id).bind(message.message_id).bind(generation_id).execute(&mut *transaction).await?;
        let completed_user = sqlx::query(
            r#"
            UPDATE conversation_messages
            SET status = 'completed', revision = revision + 1,
                updated_at = NOW()
            WHERE tenant_id = $1 AND conversation_id = $2
              AND message_id = $3 AND status = 'pending'
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(generation_id)
        .execute(&mut *transaction)
        .await?;
        if completed_user.rows_affected() != 1 {
            bail!("Pending user message is unavailable");
        }
        Self::append_message_revision(
            &mut transaction,
            tenant_id,
            conversation_id,
            generation_id,
            message.created_by,
        )
        .await?;
        let released = sqlx::query(
            r#"
            UPDATE conversations
            SET active_generation_id = NULL, revision = revision + 1,
                updated_at = NOW()
            WHERE tenant_id = $1 AND conversation_id = $2
              AND active_generation_id = $3 AND deleted_at IS NULL
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(generation_id)
        .execute(&mut *transaction)
        .await?;
        if released.rows_affected() != 1 {
            bail!("Generation reservation changed before completion");
        }
        transaction
            .commit()
            .await
            .context("Failed to commit generation completion")
    }

    /// Marks the user request failed and releases its generation reservation.
    async fn fail_generation(
        &self,
        tenant_id: &str,
        conversation_id: &str,
        generation_id: &str,
        message_id: &str,
        changed_by: &str,
    ) -> Result<()> {
        let mut transaction = self.database.tenant(tenant_id).await?;
        Self::append_event(
            &mut transaction,
            tenant_id,
            conversation_id,
            generation_id,
            "failed",
            "",
        )
        .await?;
        let failed = sqlx::query(
            r#"
            UPDATE conversation_messages
            SET status = 'failed', revision = revision + 1,
                updated_at = NOW()
            WHERE tenant_id = $1 AND conversation_id = $2
              AND message_id = $3 AND status = 'pending'
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(message_id)
        .execute(&mut *transaction)
        .await?;
        if failed.rows_affected() != 1 {
            bail!("Pending user message is unavailable");
        }
        Self::append_message_revision(
            &mut transaction,
            tenant_id,
            conversation_id,
            message_id,
            changed_by,
        )
        .await?;
        let released = sqlx::query(
            r#"
            UPDATE conversations
            SET active_generation_id = NULL, revision = revision + 1,
                updated_at = NOW()
            WHERE tenant_id = $1 AND conversation_id = $2
              AND active_generation_id = $3
            "#,
        )
        .bind(tenant_id)
        .bind(conversation_id)
        .bind(generation_id)
        .execute(&mut *transaction)
        .await?;
        if released.rows_affected() != 1 {
            bail!("Generation reservation changed before failure persistence");
        }
        transaction
            .commit()
            .await
            .context("Failed to commit generation failure")
    }
}

#[cfg(test)]
mod tests {
    use anyhow::{Context, Result};
    use testcontainers_modules::postgres::Postgres;
    use testcontainers_modules::testcontainers::ImageExt;
    use testcontainers_modules::testcontainers::runners::AsyncRunner;

    use super::*;

    #[tokio::test]
    async fn generation_reservation_loads_only_recent_actor_history()
    -> Result<()> {
        let (_container, store) = store().await?;
        let conversation_id = "abababababababababababababababab";
        store
            .create_conversation(
                "tenant_a",
                &NewConversation {
                    conversation_id,
                    owner_id: "user_a",
                    title: "Bounded history",
                },
            )
            .await?;
        for _ in 0..70 {
            let message_id = uuid::Uuid::new_v4().simple().to_string();
            store
                .create_message(
                    "tenant_a",
                    conversation_id,
                    &NewConversationMessage {
                        message_id: &message_id,
                        role: MessageRole::User,
                        content: "old",
                        model_alias: None,
                        status: MessageStatus::Completed,
                        created_by: "user_a",
                        attachments: &[],
                    },
                )
                .await?;
        }
        let foreign_id = uuid::Uuid::new_v4().simple().to_string();
        store
            .create_message(
                "tenant_a",
                conversation_id,
                &NewConversationMessage {
                    message_id: &foreign_id,
                    role: MessageRole::User,
                    content: "other actor",
                    model_alias: None,
                    status: MessageStatus::Completed,
                    created_by: "user_b",
                    attachments: &[],
                },
            )
            .await?;
        let generation_id = uuid::Uuid::new_v4().simple().to_string();
        let reserved = store
            .begin_generation(
                "tenant_a",
                conversation_id,
                &generation_id,
                &NewConversationMessage {
                    message_id: &generation_id,
                    role: MessageRole::User,
                    content: "current",
                    model_alias: None,
                    status: MessageStatus::Pending,
                    created_by: "user_a",
                    attachments: &[],
                },
            )
            .await?;
        anyhow::ensure!(reserved.messages.len() == 65);
        anyhow::ensure!(
            reserved
                .messages
                .iter()
                .all(|message| message.created_by == "user_a")
        );
        anyhow::ensure!(
            reserved
                .messages
                .last()
                .is_some_and(|message| message.message_id == generation_id)
        );
        Ok(())
    }

    #[tokio::test]
    async fn generation_events_are_ordered_isolated_and_terminal() -> Result<()>
    {
        let (_container, store) = store().await?;
        let conversation_id = "dddddddddddddddddddddddddddddddd";
        let generation_id = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee";
        store
            .create_conversation(
                "tenant_a",
                &NewConversation {
                    conversation_id,
                    owner_id: "user_a",
                    title: "Replay",
                },
            )
            .await?;
        store
            .begin_generation(
                "tenant_a",
                conversation_id,
                generation_id,
                &NewConversationMessage {
                    message_id: generation_id,
                    role: MessageRole::User,
                    content: "question",
                    model_alias: None,
                    status: MessageStatus::Pending,
                    created_by: "user_a",
                    attachments: &[],
                },
            )
            .await?;
        store
            .record_generation_evidence(
                "tenant_a",
                conversation_id,
                generation_id,
                &[],
            )
            .await?;
        assert!(
            store
                .generation_evidence(
                    "tenant_a",
                    conversation_id,
                    generation_id,
                    "user_a"
                )
                .await?
                .is_some()
        );
        assert!(
            store
                .generation_evidence(
                    "tenant_a",
                    conversation_id,
                    generation_id,
                    "user_b"
                )
                .await?
                .is_none()
        );
        assert!(
            store
                .generation_evidence(
                    "tenant_b",
                    conversation_id,
                    generation_id,
                    "user_a"
                )
                .await?
                .is_none()
        );
        store
            .append_generation_content(
                "tenant_a",
                conversation_id,
                generation_id,
                "answer",
            )
            .await?;
        anyhow::ensure!(
            store
                .generation_events(
                    "tenant_b",
                    conversation_id,
                    generation_id,
                    0,
                    64
                )
                .await?
                .is_empty()
        );
        store
            .complete_generation(
                "tenant_a",
                conversation_id,
                generation_id,
                &NewConversationMessage {
                    message_id: "ffffffffffffffffffffffffffffffff",
                    role: MessageRole::Assistant,
                    content: "answer",
                    model_alias: None,
                    status: MessageStatus::Completed,
                    created_by: "user_a",
                    attachments: &[],
                },
            )
            .await?;
        let first_page = store
            .generation_events(
                "tenant_a",
                conversation_id,
                generation_id,
                0,
                1,
            )
            .await?;
        anyhow::ensure!(
            matches!(first_page.as_slice(), [event] if event.sequence == 1 && event.content == "answer")
        );

        let second_page = store
            .generation_events(
                "tenant_a",
                conversation_id,
                generation_id,
                1,
                1,
            )
            .await?;
        anyhow::ensure!(
            matches!(second_page.as_slice(), [event] if event.sequence == 2 && event.kind == "completed")
        );

        let end = store
            .generation_events(
                "tenant_a",
                conversation_id,
                generation_id,
                2,
                1,
            )
            .await?;
        anyhow::ensure!(end.is_empty());
        anyhow::ensure!(
            store
                .append_generation_content(
                    "tenant_a",
                    conversation_id,
                    generation_id,
                    "late"
                )
                .await
                .is_err()
        );
        Ok(())
    }

    const ROLE_SQL: &str = r#"
        CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS
            PASSWORD 'galadril_app';
        GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;
    "#;
    /// Starts a real RLS-enforced store for persistence contract tests.
    async fn store() -> Result<(
        testcontainers_modules::testcontainers::ContainerAsync<Postgres>,
        PgConversationStore,
    )> {
        let container = Postgres::default()
            .with_init_sql(ROLE_SQL.as_bytes().to_vec())
            .with_tag("18.6-alpine")
            .start()
            .await
            .context("Failed to start PostgreSQL testcontainer")?;
        let host = container.get_host().await?;
        let port = container.get_host_port_ipv4(5432).await?;
        let database = Database::connect_with_limit(
            &format!(
                "postgres://galadril_app:galadril_app@{host}:{port}/postgres"
            ),
            1,
        )
        .await?;
        Ok((container, PgConversationStore::new(database)))
    }

    #[test]
    fn timestamp_conversion_preserves_milliseconds() -> Result<()> {
        for (nanos, expected_ms) in [
            (1_234_000_000, 1_234),
            (1_234_999_999, 1_234),
            (-1, 0),
            (-1_234_000_000, -1_234),
            (-1_234_999_999, -1_234),
            (10_000_000_000_000_000_000_i128, 10_000_000_000_000),
        ] {
            let timestamp = OffsetDateTime::from_unix_timestamp_nanos(nanos)?;
            assert_eq!(PgConversationStore::to_ms(timestamp), expected_ms);
        }
        Ok(())
    }

    #[tokio::test]
    async fn message_edits_deletions_and_failed_generations_are_versioned()
    -> Result<()> {
        let (_container, store) = store().await?;
        let tenant_id = "tenant_a";
        let conversation_id = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        store
            .create_conversation(
                tenant_id,
                &NewConversation {
                    conversation_id,
                    owner_id: "user_a",
                    title: "Persistent chat",
                },
            )
            .await?;

        let attachment = MessageAttachment {
            object_key: "tenant_a/images/one.png".to_owned(),
            kind: crate::application::ports::conversation_store::AttachmentKind::Image,
            file_name: Some("one.png".to_owned()),
            content_type: Some("image/png".to_owned()),
            size_bytes: Some(42),
        };
        let created = store
            .create_message(
                tenant_id,
                conversation_id,
                &NewConversationMessage {
                    message_id: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                    role: MessageRole::User,
                    content: "first",
                    model_alias: None,
                    status: MessageStatus::Completed,
                    created_by: "user_a",
                    attachments: std::slice::from_ref(&attachment),
                },
            )
            .await?;
        anyhow::ensure!(created.revision == 1);
        anyhow::ensure!(created.attachments == [attachment]);

        let edited = store
            .update_message(
                tenant_id,
                conversation_id,
                &created.message_id,
                created.revision,
                "edited",
                &[],
                "user_a",
            )
            .await?;
        anyhow::ensure!(edited.revision == 2);
        anyhow::ensure!(edited.content == "edited");
        anyhow::ensure!(edited.attachments.is_empty());
        store
            .delete_message(
                tenant_id,
                conversation_id,
                &edited.message_id,
                edited.revision,
                "user_a",
            )
            .await?;
        let with_deleted = store
            .get_conversation(tenant_id, conversation_id, true)
            .await?
            .context("Conversation is missing")?;
        let deleted = with_deleted
            .messages
            .iter()
            .find(|message| message.message_id == edited.message_id)
            .context("Deleted message is missing")?;
        anyhow::ensure!(deleted.revision == 3);
        anyhow::ensure!(deleted.deleted_at_ms.is_some());

        let generation_id = "cccccccccccccccccccccccccccccccc";
        store
            .begin_generation(
                tenant_id,
                conversation_id,
                generation_id,
                &NewConversationMessage {
                    message_id: generation_id,
                    role: MessageRole::User,
                    content: "fail safely",
                    model_alias: Some("writer"),
                    status: MessageStatus::Pending,
                    created_by: "user_a",
                    attachments: &[],
                },
            )
            .await?;
        store
            .fail_generation(
                tenant_id,
                conversation_id,
                generation_id,
                generation_id,
                "user_a",
            )
            .await?;
        let failed = store
            .get_conversation(tenant_id, conversation_id, false)
            .await?
            .context("Conversation is missing")?;
        let failed_message = failed
            .messages
            .iter()
            .find(|message| message.message_id == generation_id)
            .context("Failed message is missing")?;
        anyhow::ensure!(failed_message.status == MessageStatus::Failed);
        anyhow::ensure!(failed_message.revision == 2);
        anyhow::ensure!(failed.active_generation_id.is_none());
        Ok(())
    }
}
