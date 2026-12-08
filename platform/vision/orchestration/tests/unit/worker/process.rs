//! Process transport tests for framing, deadlines and child cleanup.

use std::error::Error;
use std::num::NonZeroUsize;
use std::time::Duration;

use tokio::io::BufReader;
use tokio::process::Command;
use tokio::time::{Instant, sleep, timeout};

use super::{Process, ProcessError, read_frame};

fn limit() -> NonZeroUsize {
    NonZeroUsize::new(8).unwrap_or(NonZeroUsize::MIN)
}

fn deadline() -> Instant {
    Instant::now() + Duration::from_secs(5)
}

#[tokio::test]
async fn exchanges_multiple_frames_and_retains_confirmed_exit()
-> Result<(), Box<dyn Error>> {
    let mut process = Process::spawn(Command::new("cat"), limit())?;

    assert_eq!(
        process
            .exchange(br#"{"id":1}"#.to_vec(), deadline())
            .await?,
        br#"{"id":1}"#
    );
    assert_eq!(
        process
            .exchange(br#"{"id":2}"#.to_vec(), deadline())
            .await?,
        br#"{"id":2}"#
    );

    let exit = process.shutdown().await?;
    assert_eq!(process.shutdown().await?, exit);
    assert!(matches!(
        process.exchange(b"null".to_vec(), deadline()).await,
        Err(ProcessError::Closed)
    ));

    Ok(())
}

#[tokio::test]
async fn rejects_invalid_request_without_writing_to_worker()
-> Result<(), Box<dyn Error>> {
    let mut process = Process::spawn(Command::new("cat"), limit())?;

    for frame in [Vec::new(), b"a\nb".to_vec(), vec![255], vec![b'a'; 9]] {
        assert!(matches!(
            process.exchange(frame, deadline()).await,
            Err(ProcessError::InvalidRequest)
        ));
    }
    assert_eq!(
        process.exchange(b"null".to_vec(), deadline()).await?,
        b"null"
    );

    process.shutdown().await?;

    Ok(())
}

#[tokio::test]
async fn deadline_reports_failure_only_after_the_worker_is_reaped()
-> Result<(), Box<dyn Error>> {
    let mut command = Command::new("sleep");
    command.arg("30");
    let mut process = Process::spawn(command, limit())?;

    let result = process
        .exchange(
            b"null".to_vec(),
            Instant::now() + Duration::from_millis(100),
        )
        .await;

    assert!(matches!(result, Err(ProcessError::Deadline)));
    assert!(process.exit.is_some());
    assert!(matches!(
        process.exchange(b"null".to_vec(), deadline()).await,
        Err(ProcessError::Closed)
    ));

    Ok(())
}

#[tokio::test]
async fn dropping_inflight_exchange_retires_and_reaps_worker()
-> Result<(), Box<dyn Error>> {
    let mut command = Command::new("sleep");
    command.arg("30");
    let mut process = Process::spawn(command, limit())?;

    {
        let exchange = process.exchange(b"null".to_vec(), deadline());
        tokio::pin!(exchange);
        tokio::select! {
            biased;
            result = &mut exchange => return Err(format!("worker unexpectedly replied: {result:?}").into()),
            () = sleep(Duration::from_millis(50)) => {}
        }
    }

    wait_for_supervisor(&process).await?;
    process.shutdown().await?;

    Ok(())
}

#[tokio::test]
async fn observes_a_worker_that_exits_without_a_request()
-> Result<(), Box<dyn Error>> {
    let mut process = Process::spawn(Command::new("true"), limit())?;

    wait_for_supervisor(&process).await?;
    assert!(matches!(
        process.exchange(b"null".to_vec(), deadline()).await,
        Err(ProcessError::Closed)
    ));
    assert!(process.shutdown().await?.success());

    Ok(())
}

async fn wait_for_supervisor(
    process: &Process,
) -> Result<(), tokio::time::error::Elapsed> {
    timeout(Duration::from_secs(2), async {
        while process
            .owner
            .as_ref()
            .is_some_and(|owner| !owner.is_finished())
        {
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
}

#[tokio::test]
async fn response_framing_distinguishes_invalid_and_truncated_frames()
-> Result<(), Box<dyn Error>> {
    let mut reader = BufReader::with_capacity(2, &b"12345678\nnull\n"[..]);
    assert_eq!(read_frame(&mut reader, limit()).await?, b"12345678");
    assert_eq!(read_frame(&mut reader, limit()).await?, b"null");

    for input in [&b"\n"[..], &[255, b'\n'][..], &b"123456789\n"[..]] {
        let mut reader = BufReader::with_capacity(2, input);
        assert!(matches!(
            read_frame(&mut reader, limit()).await,
            Err(ProcessError::InvalidResponse)
        ));
    }

    for input in [&b""[..], &b"12345678"[..]] {
        let mut reader = BufReader::with_capacity(2, input);
        assert!(matches!(
            read_frame(&mut reader, limit()).await,
            Err(ProcessError::IncompleteResponse)
        ));
    }

    Ok(())
}

#[tokio::test]
async fn malformed_worker_reply_terminates_session_and_requires_replacement()
-> Result<(), Box<dyn Error>> {
    let mut command = Command::new("/bin/sh");
    command.args([
        "-c",
        "while IFS= read -r frame; do printf '%s\\n' 123456789; done",
    ]);
    let mut process = Process::spawn(command, limit())?;

    assert!(matches!(
        process.exchange(b"null".to_vec(), deadline()).await,
        Err(ProcessError::InvalidResponse)
    ));
    assert!(process.exit.is_some());
    assert!(matches!(
        process.exchange(b"null".to_vec(), deadline()).await,
        Err(ProcessError::Closed)
    ));

    let mut replacement = Process::spawn(Command::new("cat"), limit())?;
    assert_eq!(
        replacement.exchange(b"null".to_vec(), deadline()).await?,
        b"null"
    );
    replacement.shutdown().await?;

    Ok(())
}

#[tokio::test]
async fn graceful_shutdown_closes_stdin_before_reaping()
-> Result<(), Box<dyn Error>> {
    let mut process = Process::spawn(Command::new("cat"), limit())?;

    let exit = process.shutdown_gracefully(deadline()).await?;
    assert!(!exit.forced);
    assert!(exit.status.success());
    assert_eq!(process.shutdown().await?, exit.status);

    Ok(())
}

#[tokio::test]
async fn graceful_shutdown_forces_and_reaps_after_deadline()
-> Result<(), Box<dyn Error>> {
    let mut command = Command::new("sleep");
    command.arg("30");
    let mut process = Process::spawn(command, limit())?;

    let exit = process
        .shutdown_gracefully(Instant::now() + Duration::from_millis(100))
        .await?;
    assert!(exit.forced);
    assert!(!exit.status.success());
    assert_eq!(process.shutdown().await?, exit.status);

    Ok(())
}
