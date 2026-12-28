//! Controlled finite identification transfer without a publication grant.

use std::io;
use std::process::ExitCode;

fn main() -> ExitCode {
    if paired_fixture::review_finite(io::stdin().lock()).is_err() {
        return ExitCode::FAILURE;
    }
    println!("Identification");
    ExitCode::SUCCESS
}
