//! Independent examples over transaction time, valid time and present rights.

use super::answer;

const FIRST: &str = "1\ta\tput\tedge\tx\ty\tday\tpos\t1\t51\talpha\n";
const RIVAL: &str = "1\tb\tput\tedge\tx\ty\tday\tneg\t1\t101\tbeta\n";
const REVISED: &str = "2\ta\tput\tedge\tx\ty\tnight\tneg\t41\t101\tgamma\n";
const RETIRED: &str = "3\ta\tdrop\tedge\tx\ty\tnight\tneg\t41\t101\tdelta\n";

fn query(cut: u8, valid: u8, denied: &str) -> String {
    format!("{cut}\t{valid}\t{denied}\n{FIRST}{RIVAL}{REVISED}{RETIRED}")
}

#[test]
fn no_fallback_or_context_filter_and_no_cancellation_of_opposites() {
    for tick in 1..=100 {
        let old = if tick <= 50 { FIRST } else { "" };
        let current = if tick >= 41 { REVISED } else { "" };
        for (cut, a) in [(1, old), (2, current), (3, "")] {
            assert_eq!(
                answer(&query(cut, tick, "none")),
                Ok(format!("{a}{RIVAL}"))
            );
        }
    }
}

#[test]
fn present_denial_covers_historical_support_and_withdrawal() {
    for cut in 1..=3 {
        for tick in [1, 50, 100] {
            for source in ["alpha", "beta", "gamma", "delta"] {
                let future = (source == "gamma" && cut == 1)
                    || (source == "delta" && cut < 3);
                let result = answer(&query(cut, tick, source));
                if future {
                    assert_eq!(result, answer(&query(cut, tick, "none")));
                    assert!(result.is_ok());
                } else {
                    assert!(result.is_err());
                }
            }
        }
    }
}

#[test]
fn malformed_future_invalidates_the_entire_batch() {
    let base = query(1, 50, "none");
    for invalid in [
        base.replace("3\ta", "4\ta"),
        base.replace("3\ta", "3\tc"),
        base.replace("delta", "gamma"),
        base.replace("drop\tedge", "drop\tobserve"),
        base.replace("night\tneg", "night\tbad"),
        base.replace("41\t101", "41\t41"),
        base.replace(FIRST, RIVAL),
        base.replace(RIVAL, FIRST),
        base.replace("delta", "a-b"),
        base.replace("delta", "none"),
        base.replace("101", "102"),
        base.replace("101", "0101"),
        base.replace("101", "+101"),
        base.replace('\n', "\r\n"),
        base.trim_end().to_owned(),
        format!("{base}\n"),
        format!("{base}4\ta\tput\tedge\tx\ty\tday\tneg\t1\t2\tx\n"),
        query(4, 1, "none"),
        query(1, 0, "none"),
        query(1, 101, "none"),
        format!("1\t1\tnone\n{RIVAL}{FIRST}"),
    ] {
        assert!(answer(&invalid).is_err());
    }
}

#[test]
fn exact_record_budget() {
    let mut body = String::new();
    for index in 0..64 {
        body.push_str(&FIRST.replace("\ta\t", &format!("\ta{index:02}\t")));
    }
    let frame = format!("1\t1\tnone\n{body}");
    assert_eq!(answer(&frame), Ok(body));
    assert!(answer(&format!("{frame}{RIVAL}")).is_err());
}
