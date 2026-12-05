use std::error::Error;

use serde_json::json;

use super::RuntimeConfig;

#[test]
fn accepts_text_flags_and_passes_only_configured_child_environment()
-> Result<(), Box<dyn Error>> {
    let limits = json!({
        "cpu_millis": 1000, "memory_bytes": 1073741824, "gpu_millis": 0, "vram_bytes": 0
    });
    let config: RuntimeConfig = serde_json::from_value(json!({
        "mode": "local",
        "program": "/usr/bin/python3",
        "args": ["--profiles", "/etc/vision/profiles.json"],
        "environment": {"PYTHONUNBUFFERED": "1"},
        "capacity": limits,
        "tenant_capacity": limits,
        "worker_limit": 1,
        "queue_capacity": 1,
        "idle_seconds": 10,
        "lifecycle_seconds": 30,
        "execution_seconds": 60
    }))?;
    let (profile, _, _) = config.profile()?;
    let command = profile.command();
    let command = command.as_std();

    assert!(
        command
            .get_args()
            .eq(["--profiles", "/etc/vision/profiles.json"])
    );
    assert_eq!(command.get_envs().count(), 1);
    assert!(command.get_envs().any(|(name, value)| {
        name == "PYTHONUNBUFFERED" &&
            value.is_some_and(|content| content == "1")
    }));

    Ok(())
}
