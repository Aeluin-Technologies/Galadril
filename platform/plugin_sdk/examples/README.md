# A linked analytical template

Run `bazel test --config=remote //platform/plugin_sdk/examples:linked_test --test_output=all`.
The example prints a pivot counting synthetic events by entity, then verifies
that an event cannot be its own dimension. Each event references one entity
and entity keys are assumed unique. Validation checks the declaration only.
Registry admission and authorized source binding still precede any row access.
