//! Inspect decoded PDF dictionaries, including names escaped with #xx.
//! No scripting, external content, interactive forms, encryption or
//! attachments.

use anyhow::{Result, ensure};
use lopdf::{Dictionary, Document, LoadOptions, Object};

fn forbidden(name: &[u8]) -> bool {
    matches!(
        name,
        b"JavaScript" |
            b"JS" |
            b"Launch" |
            b"OpenAction" |
            b"AA" |
            b"RichMedia" |
            b"Movie" |
            b"Sound" |
            b"Screen" |
            b"Rendition" |
            b"3D" |
            b"SubmitForm" |
            b"ImportData" |
            b"GoToR" |
            b"GoToE" |
            b"GoTo3DView" |
            b"AcroForm" |
            b"XFA" |
            b"EmbeddedFile" |
            b"EmbeddedFiles" |
            b"Filespec" |
            b"FileAttachment" |
            b"EF" |
            b"Encrypt" |
            b"FDecodeParms" |
            b"FFilter"
    )
}

fn dictionary(fields: &Dictionary, depth: u8) -> Result<()> {
    for (name, value) in fields.iter() {
        ensure!(!forbidden(name));
        inspect(value, depth)?;
    }
    Ok(())
}

fn inspect(value: &Object, depth: u8) -> Result<()> {
    ensure!(depth < 64);
    match value {
        Object::Dictionary(fields) => dictionary(fields, depth + 1)?,
        Object::Stream(stream) => {
            ensure!(!stream.dict.has(b"F"));
            dictionary(&stream.dict, depth + 1)?;
        },
        Object::Name(name) => ensure!(!forbidden(name)),
        Object::Array(items) => {
            for item in items {
                inspect(item, depth + 1)?;
            }
        },
        Object::String(s, _) => {
            let value = s.trim_ascii_start();
            for scheme in
                [b"javascript:".as_slice(), b"data:", b"file:", b"vbscript:"]
            {
                ensure!(
                    !value
                        .get(..scheme.len())
                        .is_some_and(|p| p.eq_ignore_ascii_case(scheme))
                );
            }
        },
        _ => {},
    }
    Ok(())
}

pub(super) fn check(bytes: &[u8]) -> Result<()> {
    ensure!(
        bytes.starts_with(b"%PDF-") &&
            bytes.trim_ascii_end().ends_with(b"%%EOF")
    );
    let mut options =
        LoadOptions::with_max_decompressed_size(16 * 1024 * 1024);
    options.strict = true;
    let document = Document::load_mem_with_options(bytes, options)?;
    ensure!(!document.is_encrypted() && document.objects.len() <= 100_000);
    document.catalog()?;
    dictionary(&document.trailer, 0)?;
    for item in document.objects.values() {
        inspect(item, 0)?;
    }
    let pages = document.page_iter().take(1001).count();
    ensure!((1..=1000).contains(&pages));
    Ok(())
}

#[cfg(test)]
mod tests {
    use lopdf::{Object, dictionary};

    use super::*;

    fn fixture(action: bool) -> Result<Vec<u8>> {
        let mut document = Document::with_version("1.7");
        let pages = document.new_object_id();
        let page=document.add_object(dictionary!{
            "Type"=>"Page","Parent"=>pages,"MediaBox"=>vec![0.into(),0.into(),200.into(),100.into()]
        });
        document.objects.insert(
            pages,
            Object::Dictionary(dictionary! {
                "Type"=>"Pages","Kids"=>vec![page.into()],"Count"=>1
            }),
        );
        let mut root = dictionary! {"Type"=>"Catalog","Pages"=>pages};
        if action {
            root.set("OpenAction",dictionary!{"S"=>"JavaScript","JS"=>Object::string_literal("null")});
        }
        let id = document.add_object(root);
        document.trailer.set("Root", id);
        let mut bytes = Vec::new();
        document.save_to(&mut bytes)?;
        Ok(bytes)
    }

    #[test]
    fn distinguishes_valid_page_graph_from_active_objects_and_truncation()
    -> Result<()> {
        let mut doc = fixture(false)?;
        check(&doc)?;
        doc.truncate(doc.len().saturating_sub(16));
        assert!(check(&doc).is_err());
        assert!(check(&fixture(true)?).is_err());
        Ok(())
    }
}
