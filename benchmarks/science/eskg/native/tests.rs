use super::*;

fn run(text: &str, arm: Arm) -> Result<Vec<usize>, Error> {
    retrieve(text.as_bytes(), arm, || Ok(()))
}

#[test]
fn lexical_preserves_repetition_unicode_ties_and_no_hit() -> Result<(), Error>
{
    let source = "4 0\nÉté été\nHiver\nÉté ski\nÉté ski\n";
    assert_eq!(run(&format!("{source}ÉTÉ été\n"), Arm::Bm25)?, [0, 2, 3]);
    assert!(run(&format!("{source}absent\n"), Arm::Bm25)?.is_empty());
    assert_eq!(run(&format!("{source}SKI\n"), Arm::Bm25)?, [2, 3]);
    Ok(())
}

fn axis(x: &str, y: &str) -> String {
    format!("{x} {y}{}\n", " 0".repeat(1022))
}

#[test]
fn graph_propagates_over_positive_links_without_changing_lexical_order()
-> Result<(), Error> {
    let a = axis("1", "0");
    let b = axis("0", "1");
    let text = format!("3 1024\nmatch\n{a}absent\n{b}absent\n{b}match\n{a}");
    assert_eq!(run(&text, Arm::Walk)?, [1, 2, 0]);
    assert_eq!(run(&text, Arm::Seeds)?, [0, 1, 2]);
    assert_eq!(run("3 0\nmatch\nabsent\nabsent\nmatch\n", Arm::Bm25)?, [0]);
    Ok(())
}

#[test]
fn never_fall_back_after_malformed_vector_or_extra_fields() {
    for coordinates in [
        axis("NaN", "0"),
        axis("0", "0"),
        axis("1", "1"),
        axis("1", "inf"),
        "1 0\n".into(),
    ] {
        let wire =
            format!("1 1024\nmatch\n{coordinates}match\n{}", axis("1", "0"));
        assert!(run(&wire, Arm::Walk).is_err());
    }
    for wire in [
        "0 0\nx\n",
        "129 0\n",
        "1 0\nx\nx\nextra\n",
        "1 0\nx\nx",
        "1 1\nx\n1\nx\n1\n",
        "1 0\nx\r\nx\n",
    ] {
        assert!(run(wire, Arm::Bm25).is_err());
    }
}

#[test]
fn seal_is_after_the_complete_index_and_before_query_validation() {
    use std::cell::Cell;
    for (wire, sealed) in [
        ("1 0\n", false),
        ("1 0\nword\n", true),
        ("1 0\nword\nquery", true),
    ] {
        let called = Cell::new(false);
        let result = retrieve(wire.as_bytes(), Arm::Bm25, || {
            called.set(true);
            Ok(())
        });
        assert!(result.is_err());
        assert_eq!(called.get(), sealed);
    }
    let mut buffer = "1 0\nword\nquery\n".as_bytes();
    assert_eq!(
        retrieve(&mut buffer, Arm::Bm25, || Err(Error::Denied)),
        Err(Error::Denied)
    );
    assert_eq!(buffer, b"query\n");
}

#[test]
fn budget_caps_are_inclusive_without_truncation() -> Result<(), Error> {
    let row = format!("{}\n", "ab ".repeat(4998));
    let input = format!("30 0\n{}ab\n", row.repeat(30));
    assert_eq!(run(&input, Arm::Bm25)?, (0..30).collect::<Vec<_>>());
    let extra = input.replacen("ab ", "ab ab ", 1);
    assert_eq!(run(&extra, Arm::Bm25), Err(Error::Budget));
    let max = format!("128 0\n{}word\n", "word\n".repeat(128));
    assert_eq!(run(&max, Arm::Bm25)?, (0..128).collect::<Vec<_>>());
    assert_eq!(
        run(&format!("1 0\nword\n{}\n", "é".repeat(2049)), Arm::Bm25),
        Err(Error::Budget)
    );
    Ok(())
}

#[test]
fn identical_vectors_keep_ordinal_ties_and_three_neighbors()
-> Result<(), Error> {
    let snap = graph(5)?;
    let docs = snap
        .records()
        .iter()
        .map(|r| Segment {
            id: &r.reference,
            tokens: &[],
            vector: &[1.],
        })
        .collect::<Vec<_>>();
    let edges = links(&docs)?;
    assert_eq!(edges.len(), 15);
    for source in 0..5 {
        let targets = edges
            .iter()
            .filter(|edge| ordinal(edge.from) == Ok(source))
            .map(|edge| ordinal(edge.to))
            .collect::<Result<Vec<_>, Error>>()?;
        assert_eq!(
            targets,
            (0..5).filter(|i| *i != source).take(3).collect::<Vec<_>>()
        );
    }
    Ok(())
}

#[test]
fn vectors_are_mandatory_even_without_any_lexical_match() -> Result<(), Error>
{
    let a = axis("1", "0");
    let b = axis("-1", "0");
    for arm in [Arm::Seeds, Arm::Walk] {
        assert!(run("1 0\ntext\nquery\n", arm).is_err());
        assert!(run(&format!("1 1024\nword\n{a}absent\n"), arm).is_err());
        assert_eq!(
            run(&format!("2 1024\nsame\n{a}same\n{b}none\n{b}"), arm)?,
            [1, 0]
        );
    }
    Ok(())
}

#[test]
fn scalar_limit_is_not_a_byte_limit() {
    assert!(
        run(&format!("1 0\n{}\nx\n", "é".repeat(16384)), Arm::Bm25).is_ok()
    );
    assert_eq!(
        run(&format!("1 0\n{}\nx\n", "é".repeat(16385)), Arm::Bm25),
        Err(Error::Budget)
    );
}

#[test]
fn refusals_are_terminal_control_frames_after_denial() -> Result<(), Error> {
    for (wire, frames) in [
        ("129 0\n", vec!["REFUSED"]),
        ("1 0\nword\n\n", vec!["SEALED", "REFUSED"]),
        ("1 0\nword\nother\n", vec!["SEALED", ""]),
        ("1 0\nword\nword\n", vec!["SEALED", "0"]),
    ] {
        let mut lines = Vec::new();
        serve(wire.as_bytes(), Arm::Bm25, |s| {
            lines.push(s.to_owned());
            Ok(())
        })?;
        assert_eq!(lines, frames);
    }
    let mut sends = 0;
    let result = serve("1 0\nword\nword\n".as_bytes(), Arm::Bm25, |_| {
        sends += 1;
        Err(Error::Unavailable)
    });
    assert_eq!(sends, 1);
    assert_eq!(result, Err(Error::Unavailable));
    Ok(())
}
