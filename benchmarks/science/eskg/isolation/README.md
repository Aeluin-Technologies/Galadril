# Matched worker confinement

Synthetic development only. No dataset, grader, model or score is included.
The trusted scheduler launches one reviewed implementation in a fresh macOS
Seatbelt process. This boundary cannot authenticate the scheduler or prove that
arbitrary code follows the study protocol.

## Before launch

* The private grader owns the original open file, checks its release digest and
  creates a second hard link named `source` in the same private directory.
  Pass the authenticated device and inode as `source_identity`. Omitting the
  identity is for a single-link synthetic canary only. Recheck the open file
  and alias after use. The grader removes the alias even on failure.
* The scheduler owns a private, label-free scratch root, a running cumulative
  meter and an absolute monotonic deadline. It must choose fixed arguments and
  neutral absolute paths independent of item, outcome, method roster and split.
  Keep all source, grader and other worker state outside every runtime grant.
* A trusted freeze manifest must authenticate the complete runtime including
  libraries, imports, assets, launch arguments and host. The supervisor checks
  the worker and interpreter SHA-256 pins. It does **not** authenticate every
  library or model byte. Use an immutable, separately verified, link-free
  runtime inventory. Never grant a checkout, general package store, home
  directory or model cache. Python import roots do not confer read permission.
  No concurrent writer may replace authenticated files during a launch.

## Effective scope

The fixed shell command disables core dumps before replacing itself with
`sandbox-exec`. It passes arguments positionally. There is no shell interpolation
of worker data. Only stdin and stdout are pipes. Stderr goes to the null device.
Seatbelt denies operations by default, explicitly denies process inspection,
executable mapping outside approved code and NVRAM, and grants no network,
Mach service, subprocess creation or accelerator access. The only permitted
exec target is the pinned executable itself. Self-exec retains Seatbelt,
the same PID, the original ledger and the current protocol phase.

On the tested macOS host, launch requires data access to the literal filesystem
root. This permits listing top-level names, with no recursive grant. Keep
all root names independent of study labels. Rust initialization requires
`hw.pagesize_compat`. Python allows the disposable working directory, the
null sink, system randomness, literal asset ancestor metadata, and the five
uname sysctls required by NumPy. Removing any one of `kern.ostype`,
`kern.osrelease`, `kern.version`, `hw.machine` or `kern.hostname` failed the
local import test. The host name must be fixed, independent of study labels
and absent from all reports. Writable scratch is opt-in. A new random
subdirectory is removed after teardown. Resource enforcement including
aggregate scratch usage belongs to the external meter.

## Exchange

Require explicit permission denial for the neutral source alias, grader
control and sibling control before accepting `DENIED`. Controls are real
files, separate from the protected source. The pinned worker implements
the three checks. The supervisor verifies the acknowledgment, not its
truthfulness. A fresh worker receives exactly one document frame, may
return private features, and must send `SEALED` before the single query
write. The scheduler owns semantic validation of document and query bytes,
feature binding and parsing of the final ordinal list. Require a single
bounded LF-terminated response followed by EOF and a successful exit.
A literal pre-seal `REFUSED` is a distinct typed refusal. Unexpected controls
or a missing acknowledgment stop the attempt. The caller must invalidate
the study on an isolation error. No retries or alternate launcher.

## Synthetic checks

Run in this directory on a macOS host that allows Seatbelt installation.

```sh
uv run --offline --no-project --python 3.13 python -B -m unittest -v test_supervisor
```

Nested sandboxes may reject installation. There is no unsandboxed fallback.
The portable test verifies fail-closed admission. Linux runners skip tests
requiring macOS, so a green Linux target alone cannot qualify this profile.
The tests use only generated controls and workers. A separate local smoke
test paired the native BM25 worker with the cumulative meter and two
synthetic documents. No evidence here qualifies a release, a model,
an accelerator or a scoring run.
