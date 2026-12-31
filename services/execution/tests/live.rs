//! Real gRPC client and fixture initializer for the isolated Docker test.
use std::fs::{
    File, Permissions, create_dir_all, read, set_permissions, write,
};
use std::io::Read;
use std::net::{SocketAddr, TcpStream};
use std::os::unix::fs::{PermissionsExt, chown};
use std::path::Path;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use anyhow::{Result, ensure};
use galadril_execution_protocol::client::{Approval, Client};
use galadril_execution_protocol::sealed::Scope;
use galadril_execution_protocol::{Key, digest};
use serde_json::json;

/// Encode the fixture content address in canonical OCI form.
fn hex(bytes: &[u8]) -> Result<String> {
    encoded(digest(bytes))
}

/// Use the manifest digest itself as the approved launch identity.
fn encoded(bytes: [u8; 32]) -> Result<String> {
    use std::fmt::Write as _;
    let mut name = String::with_capacity(64);
    for byte in bytes {
        write!(&mut name, "{byte:02x}")?;
    }
    Ok(name)
}

/// Package an actual static test worker into an immutable OCI layout.
fn sealed_fixture(program: &str) -> Result<[u8; 32]> {
    let dir = Path::new("/artifacts/blobs/sha256");
    create_dir_all(dir)?;
    let executable = read(program)?;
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

/// Match disposable caller identities to their operator classes.
fn binding(mode: &str) -> (&'static str, &'static str) {
    match mode {
        "scribe" => ("scribe", "sealed.v1"),
        "sealed" | "vision" => ("vision", "sealed.v1"),
        "workspace" => ("document-compiler", "workspace.v1"),
        _ => ("gateway", "verdict.v1"),
    }
}

/// The application volume never contains the issuer key.
fn prepare_permit(key: &Key, artifact: [u8; 32], service: &str) -> Result<()> {
    let (tenant, publication, cpu) = if service == "vision" {
        write("/caller/artifact", encoded(artifact)?)?;
        ("one", [0xbb; 32], 500)
    } else {
        ("tenant-a", digest(b"publication"), 1000)
    };
    let mut metadata = json!({
        "service":service,"tenant":tenant,"artifact":artifact,
        "authorization":publication,"cpu_millis":cpu,"memory_bytes":268435456
    });
    // Publish only the typed synthetic binding, before adding the signature.
    if service == "scribe" {
        println!("{metadata}");
    }
    let now = u64::try_from(
        SystemTime::now().duration_since(UNIX_EPOCH)?.as_millis(),
    )?;
    metadata
        .as_object_mut()
        .ok_or_else(|| anyhow::anyhow!("Invalid metadata"))?
        .insert("expires_at_ms".into(), json!(now + 600_000));
    let scope: Scope = serde_json::from_value(metadata)?;
    write(
        "/caller/permit.json",
        serde_json::to_vec(&scope.approve(key)?)?,
    )?;
    Ok(())
}

/// Keep the issuer and application volumes independent after provisioning.
fn credentials(
    service: &str,
    mode: &str,
    gateway: bool,
    pod: bool,
) -> Result<Option<Key>> {
    let mut random = File::open("/dev/urandom")?;
    let mut issuer = None;
    for path in ["/keys/authority", &format!("/keys/caller-{service}")] {
        let mut bytes = [0; 32];
        random.read_exact(&mut bytes)?;
        write(path, bytes)?;
        if matches!(mode, "scribe" | "vision") {
            if path == "/keys/authority" {
                issuer = Some(Key::load(Path::new(path))?);
            } else {
                let name = format!("/caller/caller-{service}");
                let key = Path::new(&name);
                write(key, bytes)?;
                set_permissions(key, Permissions::from_mode(0o400))?;
                chown(key, Some(10001), Some(1000))?;
            }
        }
        set_permissions(
            path,
            Permissions::from_mode(if gateway { 0o440 } else { 0o400 }),
        )?;
        if !pod {
            chown(path, Some(10001), Some(1000))?;
        }
    }
    Ok(issuer)
}

/// Construct the operator command for the real worker used by this test.
fn runtime_for(mode: &str) -> Result<serde_json::Value> {
    Ok(match mode {
        "vision" => json!({
            "program":"/isolated_plugin","launcher_sha256":digest(&read("/isolated_plugin")?),
            "args":["--layout","/artifacts","--artifact-sha256","@ARTIFACT@","--parent-pid","@PARENT@","--",
                    "--profile","signalprobe","--entrypoint","count_words","--capability-id","signalprobe.algorithm.count",
                    "--capability-version","7.2.1","--publication-sha256","b".repeat(64),"--artifact-sha256","@ARTIFACT@"],
            "environment":{},"wall_seconds":10,"output_limit":65536
        }),
        "sealed" | "scribe" => json!({
            "program":"/isolated_plugin","launcher_sha256":digest(&read("/isolated_plugin")?),
            "args":["--layout","/artifacts","--artifact-sha256","@ARTIFACT@","--parent-pid","@PARENT@","--","hold"],
            "environment":{},"wall_seconds":10,"output_limit":if mode=="scribe" {65536} else {64}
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
    })
}

/// Pin the executable or OCI manifest, independent of the launcher identity.
fn fixture_artifact(mode: &str) -> Result<[u8; 32]> {
    Ok(match mode {
        "vision" => sealed_fixture("/signalprobe")?,
        "sealed" => sealed_fixture("/kernel_probe")?,
        "scribe" => sealed_fixture("/resource_resolver_probe")?,
        "workspace" => digest(&read("/artifacts/runtime/compiler-worker")?),
        _ => digest(&read("/upload-inspector")?),
    })
}

/// Provision isolated credentials and a single operator-owned slot.
fn prepare(pod: bool, mode: &str, gateway: bool) -> Result<()> {
    let (service, profile) = binding(mode);
    for path in ["/keys", "/policy", "/runtime"] {
        create_dir_all(path)?;
    }
    let issuer = credentials(service, mode, gateway, pod)?;
    let mut runtime = runtime_for(mode)?;
    let artifact = fixture_artifact(mode)?;
    let (memory, scratch) = if mode == "workspace" {
        (1073741824_u64, 67108864)
    } else if let Some(key) = issuer {
        prepare_permit(&key, artifact, service)?;
        (268435456, 0)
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

/// Measure the entire authenticated path, including the durable retirement.
/// Exclude connection setup and the first execution from the sample.
async fn measure(
    client: &Client,
    approval: &Approval,
    authority: &Key,
    mode: &str,
) -> Result<()> {
    let input = match mode {
        "workspace" => document()?,
        "sealed" => b"held".to_vec(),
        _ => {
            let mut input = b"text/plain\0".to_vec();
            input.resize(65536, b'a');
            input
        },
    };
    let mut samples = Vec::with_capacity(25);
    for index in 0..=25 {
        let start = Instant::now();
        let grant = approval.issue(
            authority,
            "tenant-a",
            b"admitted",
            digest(&input),
        )?;
        let output = client.run("tenant-a", grant, input.clone()).await?;
        check_result(mode, &output)?;
        if index > 0 {
            samples.push(start.elapsed().as_micros());
        }
    }
    samples.sort_unstable();
    println!(
        "EXECUTION_RPC {}",
        json!({"profile":mode,"samples":samples.len(),
      "p50_us":samples.get(12),"p95_us":samples.get(23),"max_us":samples.last(),
      "sum_us":samples.iter().sum::<u128>(),"input_bytes":input.len()})
    );
    Ok(())
}

/// Construct the same offline request for benchmarks and correctness tests.
fn document() -> Result<Vec<u8>> {
    Ok(serde_json::to_vec(&json!({
        "entrypoint":br"\documentclass{article}\begin{document}Hello\end{document}".as_slice(),
        "assets":[]
    }))?)
}

/// Verify the observed business response in the test client.
fn check_result(mode: &str, output: &[u8]) -> Result<()> {
    match mode {
        "workspace" => {
            ensure!(output.starts_with(b"%PDF-"), "Invalid document")
        },
        "sealed" => ensure!(
            std::str::from_utf8(output)?.trim().parse::<u32>()? > 1,
            "Invalid PID"
        ),
        _ => ensure!(output.is_empty(), "Unexpected worker output"),
    }
    Ok(())
}

/// Prepare a disposable deployment or exercise one authenticated call path.
#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    let mode = std::env::var("TEST_PROFILE").unwrap_or_default();
    let exercise = std::env::args().nth(1).unwrap_or_default();
    match exercise.as_str() {
        "gateway-ready" => {
            // The controller binds only after slot checks and journal
            // recovery. Do not load a caller key or submit an
            // inspection from a probe.
            let local = SocketAddr::from(([127, 0, 0, 1], 50071));
            TcpStream::connect_timeout(&local, Duration::from_secs(1))?;
            Ok(())
        },
        "withdraw" | "rollback" => {
            let mut denied = vec![digest(b"revoked")];
            if exercise == "withdraw" {
                denied.push(digest(b"withdrawn"));
            }
            write("/policy/next", serde_json::to_vec(&denied)?)?;
            std::fs::rename("/policy/next", "/policy/revoked.json")?;
            Ok(())
        },
        "prepare-gateway" => {
            prepare(false, "verdict", true)?;
            std::fs::copy("/policy/approval.json", "/policy/verdict.json")?;
            Ok(())
        },
        "prepare" => prepare(false, &mode, false),
        "prepare-pod" => prepare(true, &mode, false),
        _ => run(&mode, &exercise).await,
    }
}

/// Wait for cold controller startup without retrying any operation.
async fn connect(service: &str, profile: &str) -> Result<Client> {
    let mut attempts = 0;
    loop {
        let result = Client::connect(
            "http://127.0.0.1:50071",
            service,
            profile,
            Path::new(&format!("/keys/caller-{service}")),
        )
        .await;
        match result {
            Ok(client) => return Ok(client),
            Err(error) if attempts >= 600 => return Err(error),
            Err(_) => tokio::time::sleep(Duration::from_millis(100)).await,
        }
        attempts += 1;
    }
}

/// Read the disposable approval only in the trusted qualification client.
async fn run(mode: &str, exercise: &str) -> Result<()> {
    let (service, profile) = binding(mode);
    let client = connect(service, profile).await?;
    let approval =
        Approval::load(Path::new("/policy/approval.json"), service, profile)?;
    let authority = Key::load(Path::new("/keys/authority"))?;
    if exercise == "bench" {
        return measure(&client, &approval, &authority, mode).await;
    }
    if matches!(mode, "scribe" | "vision") {
        return Ok(());
    }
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
        return worker(&client, &authority, &approval, mode, exercise).await;
    }
    verdicts(&client, &authority, &approval).await
}

/// Validate termination or durable withdrawal for a fresh native child.
async fn worker(
    client: &Client,
    authority: &Key,
    approval: &Approval,
    mode: &str,
    exercise: &str,
) -> Result<()> {
    let input = if mode == "workspace" {
        document()?
    } else if matches!(exercise, "delay" | "interrupt") {
        b"!delay".to_vec()
    } else {
        b"held".to_vec()
    };
    let action: &[u8] = if matches!(exercise, "interrupt" | "denied") {
        b"withdrawn"
    } else {
        b"admitted"
    };
    let delegation =
        approval.issue(authority, "tenant-a", action, digest(&input))?;
    let response = client.run("tenant-a", delegation, input).await;
    if exercise == "denied" {
        ensure!(response.is_err(), "Withdrawn authorization reused");
        return Ok(());
    }
    check_result(mode, &response?)
}

/// Cover bursts, revoked credentials, invalid inputs and replay on real RPCs.
async fn verdicts(
    client: &Client,
    authority: &Key,
    approval: &Approval,
) -> Result<()> {
    let valid = b"text/plain\0isolated content";
    // A mixed browser upload may submit both valid files at the same time.
    // These are independent grants sharing the same single-flight class.
    let pair = || async {
        let grant =
            approval.issue(authority, "tenant-a", b"pair", digest(valid))?;
        let output = client.run("tenant-a", grant, valid.to_vec()).await?;
        ensure!(output.is_empty(), "Unexpected concurrent verdict");
        Ok::<(), anyhow::Error>(())
    };
    let (a, b) = tokio::join!(pair(), pair());
    ensure!(
        a.is_ok() && b.is_ok(),
        "Concurrent valid inspections were not serialized"
    );
    for (tenant, action, input, accepted) in [
        ("tenant-a", b"admitted".as_slice(), valid.as_slice(), true),
        ("tenant-a", b"revoked", valid, false),
        ("tenant-b", b"admitted", b"text/plain\0bad\0binary", false),
        ("tenant-b", b"admitted", valid, true),
    ] {
        let grant =
            approval.issue(authority, tenant, action, digest(input))?;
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
