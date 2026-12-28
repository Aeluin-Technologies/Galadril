//! Controlled offline replay, without a publication grant.

use std::process::ExitCode;

fn main() -> ExitCode {
    match paired_fixture::run() {
        Ok(kinds) => {
            let names: Vec<_> =
                kinds.iter().map(|kind| format!("{kind:?}")).collect();
            println!("{}", names.join(" "));
            ExitCode::SUCCESS
        },
        Err(_) => ExitCode::FAILURE,
    }
}
