//! Exercise the operator/device boundary without a network or provisioned
//! keys.

use std::num::NonZeroU64;

use vision_orchestration::deployment::*;
use vision_orchestration::model::ResourceVector;

type TestResult = Result<(), Box<dyn std::error::Error>>;

#[test]
fn fixed_tensors_and_accelerators_respect_declared_capacity() -> TestResult {
    use vision_orchestration::inference::{Backend, Shape};
    let shape = Shape::try_from(vec![1, 3, 64, 64])?;
    assert_eq!(shape.elements(), 12288);
    assert_eq!(shape.dimensions(), &[1, 3, 64, 64]);
    for dims in [
        vec![],
        vec![1, 0],
        vec![usize::MAX, 2],
        vec![1; 9],
        vec![4_194_305],
    ] {
        assert!(Shape::try_from(dims).is_err());
    }
    let host = ResourceVector::new(1, 4096, 0, 0).try_into()?;
    assert!(Backend::Cpu.supports(host));
    assert!(!Backend::TensorRt.supports(host));
    assert!(
        !Backend::TensorRt
            .supports(ResourceVector::new(1, 4096, 10, 0).try_into()?)
    );
    assert!(
        Backend::TensorRt
            .supports(ResourceVector::new(1, 4096, 10, 4096).try_into()?)
    );
    assert_eq!(Backend::TensorRt.abi(), "tensorrt.f32.v1");
    assert_eq!(Backend::Cpu.abi(), "onnx.f32.v1");
    Ok(())
}

#[test]
fn repository_names_and_provisioned_keys_survive_the_wire_boundary()
-> TestResult {
    let target = Target::new(b"abc")?;
    assert_eq!(target.len_bytes(), 3);
    assert_eq!(
        target.to_string(),
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
    let enrolled = Identity::generate()?.public();
    let bytes: [u8; 32] =
        serde_json::from_slice(&serde_json::to_vec(&enrolled)?)?;
    assert_eq!(PublicKey::from(bytes), enrolled);
    Ok(())
}

#[test]
fn assignments_require_fresh_enrolled_inventory_and_fitting_resources()
-> TestResult {
    let director = Identity::generate()?;
    let key = Identity::generate()?;
    let unit = Device {
        tenant: "lab".try_into()?,
        key: key.public(),
    };
    let hardware = Inventory {
        device: unit.clone(),
        challenge: [1; 32],
        capacity: ResourceVector::new(300, 2048, 0, 0),
        runtime: "local-v1".try_into()?,
        inference: Some("cpu".try_into()?),
    };
    let proof = key.attest(&hardware)?;
    let mut grant = Grant {
        device: unit,
        sequence: NonZeroU64::MIN,
        valid_from: 10,
        execute_until: 20,
        export_until: 30,
        restore: false,
        workload: Workload {
            revision: NonZeroU64::MIN,
            runtime: hardware.runtime.clone(),
            resources: hardware.capacity.try_into()?,
            pipeline: Target::new(b"pipeline")?,
            ontology: Target::new(b"source")?,
            model: Some(Model {
                engine: "cpu".try_into()?,
                weights: Target::new(b"weights")?,
            }),
        },
    };
    let signed = director.publish(&grant, &proof, hardware.challenge, 10)?;
    let admitted = director.public().assignment(&signed)?;
    let mut accelerated = admitted.clone();
    let mut gpu = hardware.clone();
    let name = vision_orchestration::inference::Backend::TensorRt.abi();
    gpu.inference = Some(name.try_into()?);
    accelerated
        .workload
        .model
        .as_mut()
        .ok_or("missing model")?
        .engine = name.try_into()?;
    assert_eq!(accelerated.admit(&gpu, 10), Err(Error::Incompatible));
    gpu.capacity = ResourceVector::new(300, 2048, 100, 4096);
    accelerated.workload.resources = gpu.capacity.try_into()?;
    accelerated.admit(&gpu, 10)?;
    for tick in 0..=32 {
        assert_eq!(
            admitted.admit(&hardware, tick).is_ok(),
            (10..20).contains(&tick)
        );
    }
    let mut incompatible = hardware.clone();
    incompatible.inference = None;
    assert_eq!(admitted.admit(&incompatible, 11), Err(Error::Incompatible));
    assert!(key.public().assignment(&signed).is_err());
    assert!(director.public().assignment(&proof).is_err());
    assert!(director.public().assignment(&[]).is_err());
    assert!(
        director
            .public()
            .assignment(&vec![0; MAX_ENVELOPE + 1])
            .is_err()
    );
    assert!(Target::new(&[]).is_err());
    assert!(Identity::from_pkcs8(b"bad key").is_err());
    assert!(director.attest(&hardware).is_err());
    assert!(key.publish(&grant, &proof, hardware.challenge, 10).is_err());
    let mut stale = hardware.clone();
    stale.challenge = [0; 32];
    assert!(
        director
            .publish(&grant, &key.attest(&stale)?, stale.challenge, 10)
            .is_err()
    );
    assert!(director.publish(&grant, &proof, [2; 32], 10).is_err());
    assert!(
        director
            .publish(&grant, &proof, hardware.challenge, 20)
            .is_err()
    );
    let mut corrupt = signed;
    for byte in &mut corrupt {
        *byte ^= 1;
    }
    assert!(director.public().assignment(&corrupt).is_err());
    grant.device.tenant = "other".try_into()?;
    assert!(
        director
            .publish(&grant, &proof, hardware.challenge, 10)
            .is_err()
    );
    grant.device = hardware.device.clone();
    grant.workload.resources =
        ResourceVector::new(301, 2048, 0, 0).try_into()?;
    assert!(
        director
            .publish(&grant, &proof, hardware.challenge, 10)
            .is_err()
    );
    Ok(())
}

#[test]
fn export_requires_a_bound_report_and_durable_acceptance() -> TestResult {
    let director = Identity::generate()?;
    let key = Identity::generate()?;
    let device = Device {
        tenant: "lab".try_into()?,
        key: key.public(),
    };
    let hardware = Inventory {
        device: device.clone(),
        challenge: [1; 32],
        capacity: ResourceVector::new(1, 1, 0, 0),
        runtime: "local".try_into()?,
        inference: None,
    };
    let grant = Grant {
        device,
        sequence: NonZeroU64::MIN,
        valid_from: 1,
        execute_until: 5,
        export_until: 10,
        restore: false,
        workload: Workload {
            revision: NonZeroU64::MIN,
            runtime: hardware.runtime.clone(),
            resources: hardware.capacity.try_into()?,
            pipeline: Target::new(b"pipeline")?,
            ontology: Target::new(b"source")?,
            model: None,
        },
    };
    let assignment = director.publish(
        &grant,
        &key.attest(&hardware)?,
        hardware.challenge,
        1,
    )?;
    let record = Record {
        assignment: Target::new(&assignment)?,
        timestamp_ns: NonZeroU64::MIN,
        captured: 2,
        observation: 12,
        score: 2,
        event: true,
        trace_id: [1; 16],
        span_id: [9; 8],
        duration_ns: 1500,
    };
    let signed = key.report(&record)?;
    let request = RawPermit {
        assignment: record.assignment,
        report: Target::new(&signed)?,
        payload: Target::new(b"frame")?,
        media: Media::Video,
        purpose: Purpose::Incident,
        valid_from: 4,
        expires: 9,
    };
    let permit = director.authorize_raw(
        &grant.device,
        &assignment,
        &signed,
        &request,
        4,
    )?;
    for tick in 0..=11 {
        assert_eq!(
            director.public().raw_permit(&permit, tick).is_ok(),
            (4..9).contains(&tick)
        );
    }
    assert_eq!(director.public().raw_permit(&permit, 4)?, request);
    assert!(key.public().raw_permit(&permit, 4).is_err());
    assert!(director.public().raw_permit(&assignment, 4).is_err());
    for invalid in [
        RawPermit {
            report: request.payload,
            ..request
        },
        RawPermit {
            assignment: request.payload,
            ..request
        },
        RawPermit {
            expires: 11,
            ..request
        },
        RawPermit {
            valid_from: 5,
            ..request
        },
    ] {
        assert!(
            director
                .authorize_raw(
                    &grant.device,
                    &assignment,
                    &signed,
                    &invalid,
                    4
                )
                .is_err()
        );
    }
    assert_eq!(key.public().observation(&signed)?, record);
    let mut invalid = record.clone();
    invalid.trace_id = [0; 16];
    assert!(key.report(&invalid).is_err());
    invalid.trace_id = [1; 16];
    invalid.span_id = [0; 8];
    assert!(key.report(&invalid).is_err());
    let receipt = director.receive(
        &grant.device,
        &assignment,
        &signed,
        8,
        |id, entry| {
            assert_eq!(id, Target::new(&signed)?);
            assert_eq!(entry, &record);
            Ok(())
        },
    )?;
    director.public().confirm(&signed, &receipt)?;
    assert!(director.public().confirm(&assignment, &receipt).is_err());
    assert!(
        director
            .receive(&grant.device, &assignment, &signed, 10, |_, _| Ok(()))
            .is_err()
    );
    assert!(
        director
            .receive(&grant.device, &assignment, &signed, 8, |_, _| Err(
                Error::Denied
            ))
            .is_err()
    );
    assert!(
        director
            .receive(
                &grant.device,
                &assignment,
                &director.report(&record)?,
                8,
                |_, _| Ok(())
            )
            .is_err()
    );
    Ok(())
}
