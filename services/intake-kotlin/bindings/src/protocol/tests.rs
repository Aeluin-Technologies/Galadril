use super::*;

fn request(opcode: u8, data: &[u8]) -> Result<Vec<u8>> {
    let mut bytes = vec![73, 66, 1, opcode];
    bytes.extend_from_slice(&u32::try_from(data.len())?.to_be_bytes());
    bytes.extend_from_slice(data);
    Ok(bytes)
}

#[test]
fn rejects_truncated_or_non_utf8_carriers_without_reading_a_sibling()
-> Result<()> {
    for data in [
        vec![0, 0, 0, 56, 0, 0, 0, 0],
        vec![0, 0, 0, 1, 255, 0, 0, 0, 0],
        vec![0, 0, 0, 0, 0, 0, 2, 1],
        vec![0, 0, 0, 0, 0, 0, 0, 0, 1],
    ] {
        assert!(read(&mut request(12, &data)?.as_slice()).is_err());
    }
    let mut pair = request(12, &[0, 0, 0, 0, 0, 0, 0, 1])?;
    pair.extend(request(1, &[])?);
    let mut input = pair.as_slice();
    assert!(read(&mut input).is_err());
    assert_eq!(input, request(1, &[])?);
    Ok(())
}

#[test]
fn only_known_empty_commands_and_phases_decode() -> Result<()> {
    for opcode in 0..=u8::MAX {
        let bytes = request(opcode, &[])?;
        let decoded = read(&mut bytes.as_slice());
        if !matches!(opcode, 1 | 4..=10 | 13 | 14) {
            assert!(decoded.is_err());
            continue;
        }
        let command = decoded?.context("missing command")?;
        assert_eq!(command.opcode, opcode);
        assert!(read(&mut request(opcode, &[0])?.as_slice()).is_err());
    }
    for (opcode, phase) in [
        (4, PermitPhase::Read),
        (5, PermitPhase::Publish),
        (6, PermitPhase::Rejected),
        (7, PermitPhase::Published),
    ] {
        let raw = request(opcode, &[])?;
        let command = read(&mut raw.as_slice())?.context("missing permit")?;
        let Operation::Permit(actual) = command.operation else {
            bail!("expected permit")
        };
        assert_eq!(actual, phase);
    }
    Ok(())
}

#[test]
fn reply_status_and_bounds_are_unambiguous() -> Result<()> {
    for (response, status) in [(Response::Absent, 2), (Response::Invalid, 3)] {
        let mut bytes = Vec::new();
        reply(&mut bytes, 9, Ok(response))?;
        assert_eq!(bytes, [73, 66, 1, 9, status, 0, 0, 0, 0]);
    }
    let mut bytes = Vec::new();
    let huge = Response::Data(vec![0; LIMIT + 1]);
    assert!(reply(&mut bytes, 9, Ok(huge)).is_err());
    assert!(bytes.is_empty());
    field(&mut bytes, &vec![0; LIMIT - 4])?;
    assert_eq!(bytes.len(), LIMIT);
    assert!(field(&mut bytes, &[]).is_err());
    Ok(())
}

#[test]
fn probe_rejects_foreign_commands_and_recovers_after_bad_projections()
-> Result<()> {
    let mut data = request(11, b"{}")?;
    let projection = serde_json::json!({
        "tenant": "laboratory",
        "ontology_id": "lab.samples",
        "symbol_key": "lab.samples::Sample",
        "generation": "902bc87324ef4c28912f48eb5480cd0d",
        "source_revision": "a".repeat(64),
        "block_id": "process",
        "fingerprint": "b".repeat(64)
    });
    data.extend(request(11, &serde_json::to_vec(&projection)?)?);
    let mut out = Vec::new();
    crate::serve(["--probe".into()], &mut data.as_slice(), &mut out)?;
    assert_eq!(
        out,
        [73, 66, 1, 11, 1, 0, 0, 0, 0, 73, 66, 1, 11, 0, 0, 0, 0, 0]
    );
    for args in [
        vec!["--probe".into()],
        vec!["--probe".into(), "extra".into()],
        vec!["--other".into()],
    ] {
        let raw = request(10, &[])?;
        assert!(crate::serve(args, &mut raw.as_slice(), &mut out).is_err());
    }
    Ok(())
}

#[derive(Default)]
struct Fixture {
    clears: usize,
    prepared: usize,
}

fn pin() -> Coordinates {
    Coordinates {
        tenant: "t".into(),
        pipeline: "p".into(),
        revision: "r".into(),
        source: "s".into(),
    }
}

impl Session for Fixture {
    fn connection(&self) -> (&str, &str, &str) {
        ("b", "g", "n")
    }

    fn clear(&mut self) {
        self.clears += 1;
    }

    fn open(&mut self, data: &[u8]) -> Result<usize> {
        assert_eq!(data, [1, 2, 3]);
        Ok(4097)
    }

    async fn inspect(&mut self, index: usize) -> Result<Option<String>> {
        Ok((index == 1).then(|| "t".into()))
    }

    async fn permit(
        &mut self,
        phase: PermitPhase,
    ) -> Result<Option<Coordinates>> {
        Ok((phase != PermitPhase::Rejected).then(pin))
    }

    async fn resolve(&mut self) -> Result<Coordinates> {
        Ok(pin())
    }

    async fn prepare(&mut self) -> Result<usize> {
        self.prepared += 1;
        match self.prepared {
            1 => Ok(32),
            2 => Err(InvalidRecord.into()),
            _ => bail!("Transient"),
        }
    }

    fn next(&mut self) -> Result<Signed> {
        Ok(Signed {
            pin: pin(),
            topic: "a".into(),
            key: "k".into(),
            value: vec![0, 255, 1],
            mac: [253; 32],
        })
    }
}

#[test]
fn session_encodes_only_exact_fields_and_binary_bytes() -> Result<()> {
    let mut input = Vec::new();
    let mut expected = Vec::new();
    let pin = b"\0\0\0\x01t\0\0\0\x01p\0\0\0\x01r\0\0\0\x01s";
    let mut signed = pin.to_vec();
    signed.extend(b"\0\0\0\x01a\0\0\0\x01k\0\0\0\x03\0\xff\x01\0\0\0\x20");
    signed.extend([253; 32]);
    signed.extend([0; 8]);
    type Exchange<'a> = (u8, &'a [u8], u8, &'a [u8]);
    let exchanges: &[Exchange<'_>] = &[
        (1, &[], 0, b"\0\0\0\x01b\0\0\0\x01g\0\0\0\x01n"),
        (3, &[0; 4], 1, &[]),
        (12, &[0; 8], 0, &[]),
        (2, &[1, 2, 3], 0, &[0, 0, 16, 1]),
        (3, &[0; 4], 2, &[]),
        (3, &[0, 0, 0, 1], 0, b"\0\0\0\x01t"),
        (4, &[], 0, pin),
        (8, &[], 0, pin),
        (9, &[], 0, &[0, 0, 0, 32]),
        (5, &[], 0, pin),
        (10, &[], 0, &signed),
        (7, &[], 0, pin),
        (13, &[], 0, &[]),
        (12, &[0; 8], 0, &[]),
        (9, &[], 3, &[]),
        (6, &[], 2, &[]),
        (9, &[], 1, &[]),
        (11, &[1], 1, &[]),
        (14, &[], 0, &[]),
    ];
    for &(opcode, payload, status, body) in exchanges {
        input.extend(request(opcode, payload)?);
        expected.extend([73, 66, 1, opcode, status]);
        expected.extend(u32::try_from(body.len())?.to_be_bytes());
        expected.extend(body);
    }
    let mut fixture = Fixture::default();
    let runtime = tokio::runtime::Builder::new_current_thread().build()?;
    let mut actual = Vec::new();
    let mut stream = input.as_slice();
    let _fixture = super::trace::TRACE_FIXTURE
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    crate::process(&runtime, &mut stream, &mut actual, &mut fixture)?;
    assert_eq!(actual, expected);
    assert_eq!(fixture.clears, 4);
    Ok(())
}

#[test]
fn completion_commands_have_no_payload() -> Result<()> {
    for opcode in [13, 14] {
        let frame = [73, 66, 1, opcode, 0, 0, 0, 0];
        let request = read(&mut frame.as_slice())?.context("missing")?;
        assert_eq!(request.opcode, opcode);
        let Operation::Finish(success) = request.operation else {
            bail!("Missing completion command")
        };
        assert_eq!(success, opcode == 13);
        let mut response = Vec::new();
        reply(&mut response, opcode, Ok(Response::Data(Vec::new())))?;
        assert_eq!(response, [73, 66, 1, opcode, 0, 0, 0, 0, 0]);
        let extra = [73, 66, 1, opcode, 0, 0, 0, 1, 0];
        assert!(read(&mut extra.as_slice()).is_err());
    }
    Ok(())
}

#[test]
fn trace_reset_requires_a_single_bounded_pair() -> Result<()> {
    let reset = [73, 66, 1, 12, 0, 0, 0, 8, 0, 0, 0, 0, 0, 0, 0, 0];
    assert!(read(&mut reset.as_slice())?.is_some());
    let mut malformed = reset;
    malformed[11] = 1;
    assert!(read(&mut malformed.as_slice()).is_err());
    Ok(())
}

#[test]
fn rejects_version_command_and_length_confusion() -> Result<()> {
    for frame in [
        vec![73, 66, 0, 1, 0, 0, 0, 0],
        vec![73, 66, 1, 0, 0, 0, 0, 0],
        vec![73, 66, 1, 1, 0, 0, 0, 1, 1],
        vec![73, 66, 1, 2, 0, 16, 0, 1],
        vec![73, 66, 1, 3, 0, 0, 0, 3, 0, 0, 0],
        vec![73, 66, 1, 2, 0, 0, 0, 2, 0],
        vec![73, 66],
    ] {
        assert!(read(&mut frame.as_slice()).is_err());
    }
    let mut bytes = [73, 66, 1, 3, 0, 0, 0, 4, 0, 0, 0, 7].as_slice();
    let request = read(&mut bytes)?.context("missing request")?;
    assert!(matches!(request.operation, Operation::Inspect(7)));
    assert!(read(&mut bytes)?.is_none());
    Ok(())
}

#[test]
fn never_returns_diagnostics_or_raw_credentials_on_error() -> Result<()> {
    let mut bytes = Vec::new();
    reply(&mut bytes, 4, Err(anyhow::anyhow!("sensitive")))?;
    assert_eq!(bytes, [73, 66, 1, 4, 1, 0, 0, 0, 0]);
    Ok(())
}
