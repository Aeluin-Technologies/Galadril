//! S3 quarantine verification using a confined decoder and local ClamAV.

mod antivirus;
mod quarantine;

pub(crate) use quarantine::{ExecutionControls, inspect, inspect_package};
