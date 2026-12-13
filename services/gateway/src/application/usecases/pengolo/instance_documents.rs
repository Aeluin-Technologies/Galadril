//! A workspace permission never substitutes for the Library file policy.
use anyhow::{Result, ensure};
use base64::Engine as _;
use serde_json::Value;

use super::{Authorization, PengoloService, Permission, Principal, Record};
use crate::domain::instance_workspace::Workspace;

impl PengoloService {
    /// Confirm a live, non-temporary Library link without reading bytes.
    pub(crate) async fn require_instance_document(
        &self,
        actor: &Principal<'_>,
        workspace: Workspace,
        id: &str,
    ) -> Result<Option<[u8; 32]>> {
        let file = self.file(actor, id, None, true).await?;
        check_file(self.auth.as_ref(), actor, workspace, &file).await?;
        if let Some(project) = &file.project_id {
            self.authorize_raw_project_read(actor, project).await?;
        }
        Ok(upload_checksum(&file.data))
    }
}

/// Only a ready Library file carries a checksum verified at promotion.
fn upload_checksum(data: &Value) -> Option<[u8; 32]> {
    let encoded = data.get("checksum")?.as_str()?;
    if encoded.len() != 44 {
        return None;
    }
    base64::engine::general_purpose::STANDARD
        .decode(encoded)
        .ok()?
        .try_into()
        .ok()
}

/// The Library has already checked project visibility and file lifetime.
/// Project membership alone cannot attach or read another user's file.
async fn check_file(
    auth: &dyn Authorization,
    actor: &Principal<'_>,
    workspace: Workspace,
    file: &Record,
) -> Result<()> {
    ensure!(
        file.data
            .get("compilerConfidential")
            .and_then(Value::as_bool) !=
            Some(true),
        "Document unavailable"
    );
    let project = workspace.id().simple().to_string();
    match workspace {
        Workspace::Personal(_) => {
            ensure!(
                file.owner_id == actor.user &&
                    file.project_id
                        .as_ref()
                        .is_none_or(|id| id == &project),
                "Document unavailable"
            );
        },
        Workspace::Project(_) => {
            ensure!(
                file.project_id.as_ref() == Some(&project),
                "Document outside project"
            );
            if file.owner_id != actor.user {
                ensure!(
                    auth.is_authorized(
                        actor.user,
                        actor.tenant,
                        Permission::View,
                        "document",
                        &file.id,
                        Some(actor.context)
                    )
                    .await?,
                    "Document unavailable"
                );
            }
        },
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use base64::Engine as _;
    use serde_json::json;
    use uuid::Uuid;

    use super::{
        Principal, Record, Result, Workspace, check_file, ensure,
        upload_checksum,
    };
    use crate::application::test_support::{
        AuthorizationDecision, TestAuthorization,
    };
    use crate::application::usecases::authorization::QueryContext;

    #[test]
    fn only_a_full_library_sha256_can_certify_an_import() {
        let encoded =
            base64::engine::general_purpose::STANDARD.encode([0xab; 32]);
        assert_eq!(
            upload_checksum(&json!({"checksum":encoded})),
            Some([0xab; 32])
        );
        for checksum in [json!(null), json!("invalid"), json!("A".repeat(44))]
        {
            assert_eq!(upload_checksum(&json!({"checksum":checksum})), None);
        }
    }

    #[tokio::test]
    async fn project_members_need_independent_document_access() -> Result<()> {
        let project = Uuid::new_v4();
        let workspace = Workspace::Project(project);
        let mut file = Record {
            id: "a".repeat(32),
            project_id: Some(project.simple().to_string()),
            owner_id: "owner".into(),
            data: json!({"status":"ready"}),
            expires_at: Some(4102444800000),
            revision: 1,
            updated_at: 1,
        };
        let facts = QueryContext::default();
        let owner = Principal {
            tenant: "tenant",
            user: "owner",
            context: &facts,
        };
        let member = Principal {
            tenant: "tenant",
            user: "member",
            context: &facts,
        };
        let denied = TestAuthorization::new(AuthorizationDecision::Deny);
        let allowed = TestAuthorization::new(AuthorizationDecision::Allow);
        check_file(denied.as_ref(), &owner, workspace, &file).await?;
        check_file(allowed.as_ref(), &member, workspace, &file).await?;
        ensure!(
            check_file(denied.as_ref(), &member, workspace, &file)
                .await
                .is_err()
        );
        ensure!(
            check_file(
                allowed.as_ref(),
                &member,
                Workspace::Personal(project),
                &file
            )
            .await
            .is_err()
        );
        for project_id in [None, Some(Uuid::new_v4().simple().to_string())] {
            file.project_id = project_id;
            for actor in [&owner, &member] {
                ensure!(
                    check_file(allowed.as_ref(), actor, workspace, &file)
                        .await
                        .is_err()
                );
            }
        }
        Ok(())
    }
}
