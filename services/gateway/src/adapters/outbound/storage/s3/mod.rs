//! S3 adapter used by Gateway uploads via presigned URLs.

mod attachments;
mod client;
mod instance_archives;
mod library;
mod quarantine;
mod uploads;

pub use client::S3Uploader;

#[cfg(test)]
#[path = "../../../../../tests/support/s3/mod.rs"]
mod tests;
