//! Generated bindings for the GOLC block schema.
//!
//! Archive consumers always use the verifier before accessing a block.
//!
//! Unverified root helpers are deliberately outside this crate's public API.
//!
//! ```compile_fail
//! use golc_wire::root_as_block_unchecked;
//! ```

#![deny(unsafe_code)]

#[rustfmt::skip]
#[expect(
    clippy::allow_attributes,
    clippy::allow_attributes_without_reason,
    unsafe_code,
    dead_code,
    clippy::extra_unused_lifetimes,
    clippy::undocumented_unsafe_blocks,
    clippy::unwrap_used,
    clippy::missing_errors_doc,
    clippy::missing_panics_doc,
    clippy::missing_safety_doc,
    reason = "flatc 25.12.19 generates these bindings; archive readers verify the buffer before access"
)]
mod block_generated;

pub use block_generated::{
    block_buffer_has_identifier, finish_block_buffer, root_as_block, Block,
    BlockArgs, DeclarationTag, Entry, EntryArgs, Kind, ScalarTag,
};
pub use flatbuffers::FlatBufferBuilder;
