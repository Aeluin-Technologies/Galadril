use super::super::S3Uploader;
use super::super::attachments::MAX_ATTACHMENT_BYTES;
use crate::application::ports::conversation_store::{
    AttachmentKind, MessageAttachment,
};

#[test]
fn document_attachments_require_pdf_metadata() {
    let attachment = MessageAttachment {
        object_key: "tenant_a/report.pdf".to_owned(),
        kind: AttachmentKind::Document,
        file_name: None,
        content_type: None,
        size_bytes: None,
    };
    assert!(
        S3Uploader::validate_attachment_metadata(
            &attachment,
            Some("application/pdf"),
            Some(42)
        )
        .is_ok()
    );
    assert!(
        S3Uploader::validate_attachment_metadata(
            &attachment,
            Some("application/octet-stream"),
            Some(42)
        )
        .is_err()
    );
}
#[test]
fn attachment_keys_require_an_exact_tenant_prefix() {
    assert!(matches!(
        S3Uploader::validate_tenant_object_key(
            "tenant-a/chat/image.png",
            "tenant-a"
        ),
        Ok("tenant-a/chat/image.png")
    ));
    assert!(
        S3Uploader::validate_tenant_object_key(
            "tenant-ab/chat/image.png",
            "tenant-a"
        )
        .is_err()
    );
    assert!(
        S3Uploader::validate_tenant_object_key("image.png", "tenant-a")
            .is_err()
    );
}

#[test]
fn staging_keys_require_exact_tenant_user_and_group_scope() {
    assert!(
        S3Uploader::validate_staging_key(
            "TenantA/user-a/sales/0123456789abcdef0123456789abcdef",
            "TenantA",
            "user-a",
            "sales",
        )
        .is_ok()
    );
    assert!(
        S3Uploader::validate_staging_key(
            "tenanta/user-a/sales/0123456789abcdef0123456789abcdef",
            "TenantA",
            "user-a",
            "sales",
        )
        .is_err()
    );
    assert!(
        S3Uploader::validate_staging_key(
            "TenantA/user-b/sales/0123456789abcdef0123456789abcdef",
            "TenantA",
            "user-a",
            "sales",
        )
        .is_err()
    );
    assert!(
        S3Uploader::validate_staging_key(
            "TenantA/user-a/returns/0123456789abcdef0123456789abcdef",
            "TenantA",
            "user-a",
            "sales",
        )
        .is_err()
    );
    assert!(
        S3Uploader::resolve_destination_key(
            "tenanta/raw/default/file.bin",
            "TenantA"
        )
        .is_err()
    );
}

#[test]
fn attachment_metadata_is_bounded_and_matches_media_kind() {
    let image = MessageAttachment {
        object_key: "tenant-a/chat/image.png".to_owned(),
        kind: AttachmentKind::Image,
        file_name: None,
        content_type: None,
        size_bytes: None,
    };
    assert!(
        S3Uploader::validate_attachment_metadata(
            &image,
            Some("image/png"),
            Some(1024)
        )
        .is_ok()
    );
    assert!(
        S3Uploader::validate_attachment_metadata(
            &image,
            Some("audio/mpeg"),
            Some(1024)
        )
        .is_err()
    );
    assert!(
        S3Uploader::validate_attachment_metadata(
            &image,
            Some("image/png"),
            Some(MAX_ATTACHMENT_BYTES + 1)
        )
        .is_err()
    );
    assert!(
        S3Uploader::validate_attachment_metadata(&image, None, Some(1))
            .is_err()
    );
}
