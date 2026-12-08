# Domain design and hexagonal architecture

- Identify each bounded context by its model, invariant owner and public contract.
  Keep domain rules free of transport, persistence, framework and plugin
  implementation dependencies. Application services coordinate ports, and
  adapters translate transport and persistence representations. Composition roots
  bind implementations. Plugins declare capabilities through extension contracts
  with explicit versioning and ownership.
- Define ports in business terms, such as atomic execution acquisition or scoped authorization. Keep serialization and transport details in adapters. Use the composition root to choose implementations, and enforce inward dependencies with crate boundaries or dependency tests.
- Parse at the trust boundary. Decode into a wire DTO, authorize trusted context,
  and construct the domain value through a validating factory. Preserve which
  input was invalid in a safe, structured error. Avoid handing raw strings or
  dictionaries to code that assumes invariants already hold.
- Model IDs, tenant scope, units, revisions and state with the narrowest useful
  types. Use Rust private fields and `TryFrom`, Python frozen value objects with
  validating constructors, and TypeScript classes or branded values created
  through a validating factory. Use discriminated unions and exhaustive handling
  for closed state sets. Introduce typestate when operations differ by state.
- Give functions cohesive responsibilities. Separate initialization, parsing,
  authorization, processing, persistence, observation and return with blank
  lines when phases are present. Extract a helper around an independently
  meaningful operation. Consolidate actual duplicate rules and keep unrelated
  responsibilities independent.
- Document public contracts in English, including ownership, errors, observable
  side effects and invariants. Explain ordering and failure handling when
  callers rely on those guarantees.
- Use Rustdoc headings from RFC 1574. Explain when callers receive each relevant
  error under `# Errors`, the conditions for a panic under `# Panics`, and the
  obligations of callers of an unsafe API under `# Safety`. Provide runnable
  `# Examples` where an example clarifies the contract.
- Put non-overridable Rustdoc lints on the crate root where possible. In crates
  that contain generated declarations, use the widest authored module boundary
  supported by the generator. Descendants inherit the policy.
- Use Google-style Python docstrings with `Args`, `Returns` and `Raises` when
  those sections add information about the contract. Document cancellation and
  resource cleanup where callers depend on them.
- Use TSDoc for TypeScript declarations. Describe applicable guarantees with
  `@param`, `@returns`, `@throws` and `@remarks`, and link to authoritative
  contracts with `{@link ...}`.
- Rust APIs should borrow where ownership does not transfer, use concrete
  domain types at semantic boundaries, and use generics when multiple
  representations are actually supported. Handle risk-prone operations with
  `Result`, `Option` and checked access. Keep generated or foreign bindings at
  the edge and preserve build-target visibility.
- Python adapters parse untrusted payloads with Pydantic v2. Use `object` and
  narrow it at the boundary, with protocols for typed capabilities. Keep
  untyped dependencies behind typed adapters. Prefer immutable values and
  select `slots`, buffers or views when appropriate to the allocation profile.
- TypeScript uses `unknown` at untrusted boundaries, validated constructors
  and discriminated unions. Keep type imports explicit, prefer immutable
  values and handle rejected promises. Preserve typed Vue props, events and
  slots. Validate Vue templates with Vue TSC and TypeScript files with their
  owning project configuration.
- Review change intent, API behavior, dependency direction, error paths,
  concurrency and test quality. Ask whether tests would fail on a meaningful
  regression. Preserve existing tests and lints. Review any scoped compiler
  exception against its concrete invariant and evidence.

## Source guides

- [Google Rust style](https://google.github.io/styleguide/rustguide.html)
- [Rust API documentation conventions, RFC 1574](https://rust-lang.github.io/rfcs/1574-more-api-documentation-conventions.html)
- [Microsoft Pragmatic Rust Guidelines](https://microsoft.github.io/rust-guidelines/)
- [Google Python style](https://google.github.io/styleguide/pyguide.html)
- [Google TypeScript style](https://google.github.io/styleguide/tsguide.html)
- [TSDoc specification](https://tsdoc.org/pages/spec/overview/)
- [Microsoft TypeScript compiler coding guidelines](https://github.com/microsoft/TypeScript/wiki/Coding-guidelines)
- [Google engineering practices](https://google.github.io/eng-practices/)
