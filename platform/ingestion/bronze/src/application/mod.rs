//! Galadril application logic linking multi-tenant routing, transformation
//! and streaming.

mod evidence;
pub mod layers;
pub mod parser;
pub mod pipeline;
mod preparation;
pub mod router;

pub use evidence::Evidence;
pub use preparation::{FrameEncoder, prepare_batch};
