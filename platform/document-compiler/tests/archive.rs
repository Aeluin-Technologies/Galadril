//! Exported bundles are bounded and contain only normalized relative
//! filenames.
use galadril_document_compiler::archive::Archive;

#[test]
fn archives_roundtrip_and_reject_traversal_and_duplicates()
-> anyhow::Result<()> {
    let mut archive = Archive::new();
    assert!(archive.add("../secret.tex", b"source").is_err());
    archive.add("recoursadmin.cls", b"class")?;
    assert!(archive.add("recoursadmin.cls", b"different").is_err());
    archive.add("documents/letter.pdf", b"%PDF-1.7")?;
    let bytes = archive.finish()?;
    let result = zip::ZipArchive::new(std::io::Cursor::new(bytes))?;
    assert_eq!(result.len(), 2);
    assert!(result.file_names().any(|name| name == "recoursadmin.cls"));
    Ok(())
}

#[test]
fn archives_require_entries_and_bound_the_entry_count() -> anyhow::Result<()> {
    assert!(Archive::new().finish().is_err());

    let mut archive = Archive::new();
    for index in 0..64 {
        archive.add(&format!("documents/{index}.pdf"), b"%PDF-1.7")?;
    }
    assert!(archive.add("documents/excess.pdf", b"%PDF-1.7").is_err());

    let bytes = archive.finish()?;
    let result = zip::ZipArchive::new(std::io::Cursor::new(bytes))?;
    assert_eq!(result.len(), 64);
    Ok(())
}
