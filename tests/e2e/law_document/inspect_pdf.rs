//! Check PDF objects independently of text extraction and page rasterization.

use std::io::{self, Read, Write};

use anyhow::{Context, Result, bail, ensure};
use lopdf::{Dictionary, Document, LoadOptions, ObjectId};

const ARTICLE: &[u8] =
    b"https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000006449326";
const LIMIT: u64 = 16 * 1024 * 1024;

fn signature(document: &Document, name: &str) -> Result<Option<ObjectId>> {
    let catalog = document.catalog()?;
    if name == "none" && !catalog.has(b"AcroForm") {
        return Ok(None);
    }
    let form = catalog.get_deref(b"AcroForm", document)?.as_dict()?;
    let fields = form.get_deref(b"Fields", document)?.as_array()?;
    if name == "none" {
        ensure!(fields.is_empty(), "Unexpected form field");
        return Ok(None);
    }
    ensure!(form.get(b"SigFlags")?.as_i64()? == 3);
    let [single] = fields.as_slice() else {
        bail!("Expected one signature");
    };
    let id = single.as_reference()?;
    let widget = document.get_dictionary(id)?;
    ensure!(widget.get(b"Subtype")?.as_name()? == b"Widget");
    ensure!(widget.get(b"FT")?.as_name()? == b"Sig");
    ensure!(
        widget.get(b"T")?.as_str()? == format!("galadril:{name}").as_bytes()
    );
    for key in ["V", "DV", "AP", "Parent", "Kids"] {
        ensure!(!widget.has(key.as_bytes()), "Signature must be blank");
    }
    let [left, bottom, right, top] =
        widget.get(b"Rect")?.as_array()?.as_slice()
    else {
        bail!("Invalid signature rectangle");
    };
    ensure!(right.as_float()? - left.as_float()? > 120.0);
    ensure!(top.as_float()? - bottom.as_float()? > 50.0);
    ensure!(left.as_float()? >= 0.0 && right.as_float()? <= 596.0);
    ensure!(bottom.as_float()? >= 0.0 && top.as_float()? <= 843.0);
    Ok(Some(id))
}

#[derive(Default)]
struct Links {
    internal: usize,
    legal: usize,
}

impl Links {
    fn record(
        &mut self,
        document: &Document,
        link: &Dictionary,
    ) -> Result<()> {
        let action = link.get_deref(b"A", document)?.as_dict()?;
        match action.get(b"S")?.as_name()? {
            b"URI" => {
                ensure!(action.get(b"URI")?.as_str()? == ARTICLE);
                self.legal += 1;
            },
            b"GoTo" => {
                let destination = action.get(b"D")?.as_str()?;
                ensure!(
                    destination.starts_with(b"section.") ||
                        destination.starts_with(b"section*.") ||
                        destination.starts_with(b"subsection.") ||
                        destination.starts_with(b"subsubsection."),
                    "Only section links are expected"
                );
                self.internal += 1;
            },
            _ => bail!("Unexpected action"),
        }
        Ok(())
    }
}

fn inspect(document: &Document, slot: &str, indexed: bool) -> Result<()> {
    let mut field = signature(document, slot)?;
    let mut links = Links::default();
    for page_id in document.page_iter() {
        let page = document.get_dictionary(page_id)?;
        if !page.has(b"Annots") {
            continue;
        }
        for item in page.get_deref(b"Annots", document)?.as_array()? {
            let (id, object) = document.dereference(item)?;
            let annotation = object.as_dict()?;
            match annotation.get(b"Subtype")?.as_name()? {
                b"Widget" => {
                    ensure!(id.is_some() && field.take() == id);
                    ensure!(annotation.get(b"P")?.as_reference()? == page_id);
                },
                b"Link" => links.record(document, annotation)?,
                _ => bail!("Unexpected page annotation"),
            }
        }
    }
    ensure!(field.is_none(), "Unplaced signature field");
    if indexed {
        ensure!(links.internal >= 3 && links.legal == 1, "Missing links");
    } else {
        ensure!(links.internal == 0 && links.legal == 0, "Unexpected link");
    }
    Ok(())
}

/// Extract external destinations without resolving links or exposing the PDF text.
fn destinations(document: &Document, mut output: impl Write) -> Result<()> {
    for (index, page_id) in document.page_iter().enumerate() {
        let page = document.get_dictionary(page_id)?;
        if !page.has(b"Annots") {
            continue;
        }
        for item in page.get_deref(b"Annots", document)?.as_array()? {
            let (_, object) = document.dereference(item)?;
            let annotation = object.as_dict()?;
            if annotation.get(b"Subtype")?.as_name()? != b"Link" {
                continue;
            }
            let action = annotation.get_deref(b"A", document)?.as_dict()?;
            ensure!(!action.has(b"Next"), "Chained PDF action");
            match action.get(b"S")?.as_name()? {
                b"GoTo" => continue,
                b"URI" => {
                    let url = action.get(b"URI")?.as_str()?;
                    ensure!(
                        url.len() <= 256 &&
                            url.iter().all(u8::is_ascii_graphic),
                        "Invalid legal link"
                    );
                    writeln!(
                        output,
                        "{} {}",
                        index + 1,
                        std::str::from_utf8(url)?
                    )?;
                },
                _ => bail!("Unexpected action"),
            }
        }
    }
    Ok(())
}

fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let slot = args.next().context("Missing signature role")?;
    let indexed =
        args.next().context("Missing navigation policy")? == "indexed";
    let mut bytes = Vec::new();
    io::stdin().lock().take(LIMIT + 1).read_to_end(&mut bytes)?;
    ensure!(bytes.len() as u64 <= LIMIT, "Oversized PDF");
    let options = LoadOptions::with_max_decompressed_size(16 * 1024 * 1024);
    let document = Document::load_mem_with_options(&bytes, options)?;
    if slot == "destinations" {
        return destinations(&document, io::stdout().lock());
    }
    inspect(&document, &slot, indexed)
}
