//! Seed a disposable RustFS bucket and remember the exact PUT validators.

use std::collections::HashMap;

use anyhow::{Context, Result, ensure};
use aws_config::Region;
use aws_sdk_s3::Client;
use aws_sdk_s3::config::Credentials;
use config::{Config, File};
use serde_json::json;
use sha2::{Digest, Sha256};

use crate::journal::Entry;

fn content(slot: u8) -> String {
    if matches!(slot, 42 | 43) {
        format!("id,content\nitem-{slot}-a,alpha\nitem-{slot}-b\n")
    } else {
        format!("id,content\nitem-{slot}-a,alpha\nitem-{slot}-b,beta\n")
    }
}

fn client() -> Result<Client> {
    let settings = Config::builder()
        .add_source(File::with_name("/fixture/connectors.yaml"))
        .build()
        .map_err(|_| anyhow::anyhow!("fixture bootstrap"))?;
    ensure!(settings.get_string("connectors.s3.access_key")? == "fixture");
    let credentials = Credentials::new(
        "fixture",
        settings.get_string("connectors.s3.secret_key")?,
        None,
        None,
        "fixture",
    );
    let config = aws_sdk_s3::Config::builder()
        .behavior_version_latest()
        .region(Region::new("us-east-1"))
        .endpoint_url("http://rustfs:9000")
        .force_path_style(true)
        .credentials_provider(credentials)
        .build();
    Ok(Client::from_conf(config))
}

async fn seed(client: &Client, slot: u8) -> Result<(String, Entry)> {
    let key = format!("lab/raw/default/item-{slot}.csv");
    let body = content(slot);
    let digest = format!("{:x}", Sha256::digest(body.as_bytes()));
    let size = body.len();
    let delegation = format!("delegation-{slot}");
    let marker = format!("original-{slot}");
    let put = client
        .put_object()
        .bucket("lake")
        .key(&key)
        .if_none_match("*")
        .content_type("text/csv")
        .metadata("tenant", "lab")
        .metadata("owner", "alex")
        .metadata("authz-origin", "gateway")
        .metadata("authz-permission", "ingest")
        .metadata("authz-resource", format!("raw:{key}"))
        .metadata("authz-issuer", "issuer")
        .metadata("authz-delegation-id", &delegation)
        .metadata("authz-gol-admission", &marker)
        .metadata("ingestion-sha256", &digest)
        .body(body.into_bytes().into())
        .send()
        .await
        .map_err(|_| anyhow::anyhow!("fixture upload failed"))?;
    let etag = put.e_tag().context("missing validator")?;
    let facts = json!({
        "object_key":key, "tenant":"lab", "owner":"alex",
        "sha256":digest, "size":size, "etag":etag,
        "media_type":"text/csv", "issuer":"issuer", "viewers":[],
        "delegation_id":delegation, "gol_admission":marker
    });
    Ok((key, Entry::new(slot, facts)))
}

pub(crate) async fn fixtures() -> Result<HashMap<String, Entry>> {
    let client = client()?;
    let mut objects = HashMap::new();
    for slot in 0..=45 {
        let (key, entry) = seed(&client, slot).await?;
        objects.insert(key, entry);
    }
    Ok(objects)
}
