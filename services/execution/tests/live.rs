//! Real gRPC client and fixture initializer for the isolated Docker test.
use std::fs::{
    File, Permissions, create_dir_all, read, set_permissions, write,
};
use std::io::Read;
use std::os::unix::fs::{PermissionsExt, chown};
use std::path::Path;
use std::time::Duration;

use anyhow::{Result, ensure};
use galadril_execution_protocol::client::{Approval, Client};
use galadril_execution_protocol::{Key, digest};
use serde_json::json;

fn hex(bytes: &[u8]) -> Result<String> {
    use std::fmt::Write as _;
    let mut name = String::with_capacity(64);
    for byte in digest(bytes) {
        write!(&mut name, "{byte:02x}")?;
    }
    Ok(name)
}

fn sealed_fixture() -> Result<[u8; 32]> {
    let dir = Path::new("/artifacts/blobs/sha256");
    create_dir_all(dir)?;
    let executable = read("/kernel_probe")?;
    let config = b"{}";
    let manifest = serde_json::to_vec(&json!({
        "schemaVersion":2, "mediaType":"application/vnd.oci.image.manifest.v1+json",
        "artifactType":"application/vnd.galadril.plugin.executable.v1",
        "config":{"mediaType":"application/vnd.oci.empty.v1+json","digest":format!("sha256:{}",hex(config)?),"size":config.len()},
        "layers":[{"mediaType":"application/vnd.galadril.plugin.elf.v1","digest":format!("sha256:{}",hex(&executable)?),"size":executable.len()}],
    }))?;
    for bytes in [
        config.as_slice(),
        executable.as_slice(),
        manifest.as_slice(),
    ] {
        write(dir.join(hex(bytes)?), bytes)?;
    }
    Ok(digest(&manifest))
}

fn binding(mode: &str) -> (&'static str, &'static str) {
    match mode {
        "sealed" => ("vision", "sealed.v1"),
        "workspace" => ("document-compiler", "workspace.v1"),
        _ => ("gateway", "verdict.v1"),
    }
}

fn prepare(pod: bool, mode: &str, gateway: bool) -> Result<()> {
    let (service, profile) = binding(mode);
    for path in ["/keys", "/policy", "/runtime"] {
        create_dir_all(path)?;
    }
    let mut random = File::open("/dev/urandom")?;
    for path in ["/keys/authority", &format!("/keys/caller-{service}")] {
        let mut bytes = [0; 32];
        random.read_exact(&mut bytes)?;
        write(path, bytes)?;
        set_permissions(
            path,
            Permissions::from_mode(if gateway { 0o440 } else { 0o400 }),
        )?;
        if !pod {
            chown(path, Some(10001), Some(1000))?;
        }
    }
    let mut runtime = match mode {
        "sealed" => json!({
            "program":"/isolated_plugin","launcher_sha256":digest(&read("/isolated_plugin")?),
            "args":["--layout","/artifacts","--artifact-sha256","@ARTIFACT@","--parent-pid","@PARENT@","--","hold"],
            "environment":{},"wall_seconds":10,"output_limit":64
        }),
        "workspace" => json!({
            "program":"/artifacts/runtime/compiler-worker","args":[],"wall_seconds":60,"output_limit":16777216,
            "environment":{"PATH":"/","LANG":"C.UTF-8","TECTONIC_UNTRUSTED_MODE":"1","SOURCE_DATE_EPOCH":"0",
                "DOCUMENT_COMPILER_WORKER_ROOTFS":"/artifacts/runtime","DOCUMENT_COMPILER_WORKSPACE":"@WORK@",
                "DOCUMENT_COMPILER_PARENT_PID":"@PARENT@","TMPDIR":"@WORK@","HOME":"@WORK@",
                "LD_LIBRARY_PATH":"/artifacts/runtime/usr/lib/x86_64-linux-gnu:/artifacts/runtime/lib/x86_64-linux-gnu"}
        }),
        _ => {
            json!({"program":"/upload-inspector","args":["@PARENT@"],"environment":{},"wall_seconds":10,"output_limit":0})
        },
    };
    let artifact = match mode {
        "sealed" => sealed_fixture()?,
        "workspace" => digest(&read("/artifacts/runtime/compiler-worker")?),
        _ => digest(&read("/upload-inspector")?),
    };
    let (memory, scratch) = if mode == "workspace" {
        (1073741824_u64, 67108864)
    } else {
        (536870912, 0)
    };
    let budget = json!({"cpu_millis":500,"memory_bytes":memory,"scratch_bytes":scratch});
    let slot = json!({"name":"slot-a","service":service,"profile":profile,"artifact":artifact,"budget":budget});
    runtime
        .as_object_mut()
        .ok_or_else(|| anyhow::anyhow!("Malformed fixture"))?
        .insert("slot".into(), slot.clone());
    write(
        "/policy/policy.json",
        serde_json::to_vec(&json!({
            "per_tenant":1,"per_service":1,"capacity":budget,"slots":[slot]
        }))?,
    )?;
    write(
        "/policy/revoked.json",
        serde_json::to_vec(&[digest(b"revoked")])?,
    )?;
    write(
        "/policy/approval.json",
        serde_json::to_vec(&json!({
            "service":service,"profile":profile,"artifact":artifact,
            "cpu_millis":750,"memory_bytes":memory,"scratch_bytes":scratch,"lifetime_ms":90000
        }))?,
    )?;
    write("/runtime/runtime.json", serde_json::to_vec(&runtime)?)?;
    if !pod {
        chown("/state", Some(10001), Some(1000))?;
        chown("/socket", Some(1000), Some(1000))?;
    }
    Ok(())
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    let mode = std::env::var("TEST_PROFILE").unwrap_or_default();
    let (service, profile) = binding(&mode);
    match std::env::args().nth(1).as_deref() {
        Some("withdraw" | "rollback") => {
            let mut denied = vec![digest(b"revoked")];
            if std::env::args().nth(1).as_deref() == Some("withdraw") {
                denied.push(digest(b"withdrawn"));
            }
            write("/policy/next", serde_json::to_vec(&denied)?)?;
            std::fs::rename("/policy/next", "/policy/revoked.json")?;
            return Ok(());
        },
        Some("prepare-gateway") => {
            prepare(false, "verdict", true)?;
            std::fs::copy("/policy/approval.json", "/policy/verdict.json")?;
            return Ok(());
        },
        Some("prepare") => return prepare(false, &mode, false),
        Some("prepare-pod") => return prepare(true, &mode, false),
        _ => {},
    }
    let mut attempts = 0;
    let client = loop {
        let result = Client::connect(
            "http://127.0.0.1:50071",
            service,
            profile,
            Path::new(&format!("/keys/caller-{service}")),
        )
        .await;
        match result {
            Ok(client) => break client,
            Err(error) if attempts >= 600 => return Err(error),
            Err(_) => tokio::time::sleep(Duration::from_millis(100)).await,
        }
        attempts += 1;
    };
    let approval =
        Approval::load(Path::new("/policy/approval.json"), service, profile)?;
    let authority = Key::load(Path::new("/keys/authority"))?;
    let exercise = std::env::args().nth(1).unwrap_or_default();
    if mode == "sealed" && exercise == "saturation" {
        let input = b"concurrent".to_vec();
        let other = approval.issue(
            &authority,
            "tenant-b",
            b"admitted",
            digest(&input),
        )?;
        ensure!(
            client.run("tenant-b", other, input).await.is_err(),
            "Capacity exceeded"
        );
        return Ok(());
    }
    if mode == "workspace" || mode == "sealed" {
        let input = if mode == "workspace" {
            serde_json::to_vec(&json!({
                "entrypoint":br"\documentclass{article}\begin{document}Hello\end{document}".as_slice(),
                "assets":[]
            }))?
        } else if matches!(exercise.as_str(), "delay" | "interrupt") {
            b"!delay".to_vec()
        } else {
            b"held".to_vec()
        };
        let action: &[u8] =
            if matches!(exercise.as_str(), "interrupt" | "denied") {
                b"withdrawn"
            } else {
                b"admitted"
            };
        let delegation =
            approval.issue(&authority, "tenant-a", action, digest(&input))?;
        let response = client.run("tenant-a", delegation, input).await;
        if exercise == "denied" {
            ensure!(response.is_err(), "Withdrawn authorization reused");
            return Ok(());
        }
        let output = response?;
        if mode == "workspace" {
            ensure!(output.starts_with(b"%PDF-"), "Invalid document");
        } else {
            ensure!(
                std::str::from_utf8(&output)?.trim().parse::<u32>()? > 1,
                "Invalid PID"
            );
        }
        return Ok(());
    }
    let valid = b"text/plain\0isolated content";
    for (tenant, action, input, accepted) in [
        ("tenant-a", b"admitted".as_slice(), valid.as_slice(), true),
        ("tenant-a", b"revoked", valid, false),
        ("tenant-b", b"admitted", b"text/plain\0bad\0binary", false),
        ("tenant-b", b"admitted", valid, true),
    ] {
        let grant =
            approval.issue(&authority, tenant, action, digest(input))?;
        let encoded = serde_json::to_vec(&grant)?;
        let result = client.run(tenant, grant, input.to_vec()).await;
        if accepted {
            ensure!(result?.is_empty(), "Unexpected worker output");
        } else {
            ensure!(result.is_err(), "Rejected frame succeeded");
        }
        ensure!(
            client
                .run(tenant, serde_json::from_slice(&encoded)?, input.to_vec())
                .await
                .is_err(),
            "Replayed capability"
        );
    }
    Ok(())
}
