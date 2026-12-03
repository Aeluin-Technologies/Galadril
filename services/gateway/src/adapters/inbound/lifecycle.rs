//! Owns the Gateway listeners and periodic workers during one serving run.

use std::future::Future;
use std::time::Duration;

use anyhow::{Context, Result};
use axum::{Extension, Router};
use tokio::net::TcpListener;
use tokio::sync::watch;

use super::graphql::server::WebSocketShutdown;

/// Registers process signals before listeners start accepting connections.
///
/// # Errors
///
/// Reports an unavailable signal handler or an unexpectedly closed stream.
pub(crate) fn termination_signal() -> Result<impl Future<Output = Result<()>>>
{
    #[cfg(unix)]
    let (mut terminate, mut interrupt) = {
        use tokio::signal::unix::{SignalKind, signal};
        (
            signal(SignalKind::terminate())
                .context("Failed to register Gateway SIGTERM handler")?,
            signal(SignalKind::interrupt())
                .context("Failed to register Gateway SIGINT handler")?,
        )
    };

    Ok(async move {
        #[cfg(unix)]
        {
            tokio::select! {
                received = terminate.recv() => received.context("Gateway SIGTERM handler closed"),
                received = interrupt.recv() => received.context("Gateway SIGINT handler closed"),
            }
        }
        #[cfg(not(unix))]
        tokio::signal::ctrl_c()
            .await
            .context("Gateway interrupt handler failed")
    })
}

/// Stops acceptance on both listeners and bounds the HTTP drain.
///
/// Dropping the owned maintenance future stops its timers and active ticks
/// before draining. GraphQL callbacks receive the same shutdown notification
/// and close their upgraded sockets independently of the listener's HTTP
/// drain.
///
/// # Errors
///
/// Reports listener or signal errors, unexpected maintenance completion,
/// and an expired HTTP drain deadline.
pub(crate) async fn serve(
    listener: TcpListener,
    app: Router,
    callback: Option<(TcpListener, Router)>,
    workers: impl Future<Output = ()>,
    shutdown: impl Future<Output = Result<()>>,
    drain_timeout: Duration,
) -> Result<()> {
    let (request_shutdown, shutdown_listener) = watch::channel(());
    let server = async {
        if shutdown_listener.has_changed().is_err() {
            return Ok(());
        }
        let app = app.layer(Extension(WebSocketShutdown::from(
            shutdown_listener.clone(),
        )));
        if let Some((listener_for_callback, callback_app)) = callback {
            let callback_shutdown = shutdown_listener.clone();
            tokio::try_join!(
                async {
                    axum::serve(listener, app)
                        .with_graceful_shutdown(wait_until_stopping(
                            shutdown_listener,
                        ))
                        .await
                },
                async {
                    axum::serve(listener_for_callback, callback_app)
                        .with_graceful_shutdown(wait_until_stopping(
                            callback_shutdown,
                        ))
                        .await
                },
            )
            .map(|_| ())
        } else {
            axum::serve(listener, app)
                .with_graceful_shutdown(wait_until_stopping(shutdown_listener))
                .await
        }
        .context("Server encountered a fatal error")
    };
    tokio::pin!(server);

    tokio::select! {
        biased;
        result = shutdown => result?,
        result = &mut server => return result,
        () = workers => anyhow::bail!("Gateway maintenance stopped"),
    }

    drop(request_shutdown);
    tracing::info!(event.name = "http.server.draining");
    tokio::time::timeout(drain_timeout, server)
        .await
        .context("Gateway HTTP drain deadline exceeded")?
}

async fn wait_until_stopping(mut receiver: watch::Receiver<()>) {
    // Closing the sender publishes a single shutdown event to both listeners.
    while receiver.changed().await.is_ok() {}
}

#[cfg(test)]
mod tests {
    use std::future;
    use std::net::SocketAddr;
    use std::sync::Arc;

    use axum::routing::get;
    use tokio::net::TcpStream;
    use tokio::sync::{Notify, oneshot};
    use tokio::time::{sleep, timeout};

    use super::*;

    const TEST_WINDOW: Duration = Duration::from_secs(3);

    struct WorkerExit(Option<oneshot::Sender<()>>);

    impl Drop for WorkerExit {
        fn drop(&mut self) {
            if let Some(observed) = self.0.take() {
                let _observer_dropped = observed.send(()).is_err();
            }
        }
    }

    async fn wait_until_closed(address: SocketAddr) -> Result<()> {
        timeout(TEST_WINDOW, async {
            while TcpStream::connect(address).await.is_ok() {
                sleep(Duration::from_millis(10)).await;
            }
        })
        .await
        .context("listener continued to accept connections")
    }

    #[tokio::test]
    async fn shutdown_stops_both_listeners_and_lets_active_http_finish()
    -> Result<()> {
        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let address = listener.local_addr()?;
        let callback = TcpListener::bind("127.0.0.1:0").await?;
        let callback_address = callback.local_addr()?;
        let started = Arc::new(Notify::new());
        let finish = Arc::new(Notify::new());
        let app = Router::new().route(
            "/",
            get({
                let started = Arc::clone(&started);
                let finish = Arc::clone(&finish);
                move |shutdown: Option<Extension<WebSocketShutdown>>| async move {
                    let was_serving = shutdown.as_ref().is_some_and(
                        |Extension(signal)| !signal.is_stopping(),
                    );
                    started.notify_one();
                    finish.notified().await;
                    if was_serving && shutdown.is_some_and(
                        |Extension(signal)| signal.is_stopping(),
                    ) {
                        "completed"
                    } else {
                        "shutdown notification not observed"
                    }
                }
            }),
        );
        let callback_app = Router::new().route(
            "/",
            get(
                |shutdown: Option<Extension<WebSocketShutdown>>| async move {
                    if shutdown.is_some() {
                        "unexpected GraphQL notification"
                    } else {
                        "callback"
                    }
                },
            ),
        );
        let (stop, signal) = oneshot::channel();
        let (exited, worker_exit) = oneshot::channel();
        let (worker_ready, worker_started) = oneshot::channel();
        let workers = async {
            let _exit = WorkerExit(Some(exited));
            assert!(worker_ready.send(()).is_ok());
            future::pending::<()>().await;
        };
        let serving = tokio::spawn(serve(
            listener,
            app,
            Some((callback, callback_app)),
            workers,
            async { signal.await.context("shutdown sender dropped") },
            TEST_WINDOW,
        ));
        let client = reqwest::Client::builder()
            .no_proxy()
            .timeout(TEST_WINDOW)
            .build()?;
        let in_flight =
            tokio::spawn(client.get(format!("http://{address}")).send());
        timeout(TEST_WINDOW, started.notified()).await?;
        timeout(TEST_WINDOW, worker_started).await??;
        assert_eq!(
            client
                .get(format!("http://{callback_address}"))
                .send()
                .await?
                .text()
                .await?,
            "callback"
        );

        stop.send(())
            .map_err(|()| anyhow::anyhow!("shutdown receiver dropped"))?;
        timeout(TEST_WINDOW, worker_exit)
            .await
            .context("maintenance kept running after shutdown")??;
        let (primary, secondary) = tokio::join!(
            wait_until_closed(address),
            wait_until_closed(callback_address),
        );
        primary?;
        secondary?;
        assert!(!serving.is_finished());
        finish.notify_one();

        assert_eq!(in_flight.await??.text().await?, "completed");
        timeout(TEST_WINDOW, serving).await???;
        Ok(())
    }

    #[tokio::test]
    async fn shutdown_reports_an_expired_http_drain_budget() -> Result<()> {
        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let address = listener.local_addr()?;
        let started = Arc::new(Notify::new());
        let finish = Arc::new(Notify::new());
        let app = Router::new().route(
            "/",
            get({
                let started = Arc::clone(&started);
                let finish = Arc::clone(&finish);
                move || async move {
                    started.notify_one();
                    finish.notified().await;
                }
            }),
        );
        let (stop, signal) = oneshot::channel();
        let serving = tokio::spawn(serve(
            listener,
            app,
            None,
            future::pending(),
            async { signal.await.context("shutdown sender dropped") },
            Duration::from_millis(50),
        ));
        let client = reqwest::Client::builder()
            .no_proxy()
            .timeout(TEST_WINDOW)
            .build()?;
        let in_flight =
            tokio::spawn(client.get(format!("http://{address}")).send());
        timeout(TEST_WINDOW, started.notified()).await?;
        stop.send(())
            .map_err(|()| anyhow::anyhow!("shutdown receiver dropped"))?;

        let stopped = timeout(TEST_WINDOW, serving).await;
        finish.notify_one();
        let result = stopped.context("shutdown exceeded its budget")??;
        let error = result.err().context("stuck HTTP request was drained")?;
        assert_eq!(error.to_string(), "Gateway HTTP drain deadline exceeded");
        in_flight.await??;
        Ok(())
    }
}
