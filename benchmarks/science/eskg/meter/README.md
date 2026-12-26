# Matched retrieval accounting

This implements the prospective **sampled** quality profile on Darwin. The physical hard-limit profile remains blocked. Only synthetic tests are authorized by this package.

Run one trusted controller with one active `Budget` at a time. Create a private empty scratch root before entry. Enter before projection, launch or tokenization. The supervisor must deny all worker descendants and register every direct worker using `watch(pid)` before handshake. Poll `check()` during transport and around seal and handoff, honor the absolute monotonic `deadline`, and terminate and reap on any failure. Pass the matching `os.wait4` usage to `reap` even after failure. The monitor latches breaches and leaves signal delivery and PID ownership to the supervisor. Always call `query()` exactly once before query transfer. Keep accounting active through packing, worker teardown and private store removal. Delete the empty root after exit.

Workers must enforce the same token ceilings before submitting operations. Charge each counter delta once, including probes. For the separate Metal profile the encoder must measure the default device before and after model load and at each operation, verify an increase, and supply positive cumulative high-water observations through `metal_peak`. The [Metal device counter](https://developer.apple.com/documentation/metal/mtldevice/currentallocatedsize) is instantaneous. Loading a device itself may allocate resources.

Use `report()` only after successful exit. Authenticate immutable feature receipts and their scope independently before passing `shared=receipt`. Consumers inherit full CPU, elapsed time and token costs and retain peak maxima. `failed_attempt()` preserves available partial counters on failure. A partial receipt cannot be replayed. A worker dying before publishing counters leaves incomplete accounting.

## Interpretation

* Darwin process high-water RSS comes from `getrusage` and `wait4` in bytes. Sum controller and overlapping worker maxima conservatively, then add device peak bytes even when sharing physical pages. Controller RSS is a lifetime high water. Controller and worker CPU seconds are separate and included in the total.
* Track observed thread counts including the watchdog and controller. Poll at nominal 10 ms intervals plus lifecycle checkpoints. Report actual sample count and maximum gap. Sampling can miss startup and brief allocations, thread spikes, deleted files and work during controller scheduling delays. Metal observations occur only at encoder checkpoints. No bound is inferred between observations.
* Count each disposable tree entry by the larger of logical length and allocated blocks. Reject links and special files. Lost observations, unmeasurable peaks, failed checks and incomplete lifecycles must not produce successful receipts.

From the parent directory, run `uv run --offline --no-cache --no-project python -m unittest meter.test_budget meter.test_metal` on a Mac with Metal access. Other platforms exercise the policy with synthetic process samples and verify that the device probe refuses unsupported platforms.
