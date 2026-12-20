//! A single clamd INSTREAM request. No paths, credentials, or TCP transport.

use anyhow::{Result, ensure};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio::net::UnixStream;

pub(super) async fn scan(content: &[u8]) -> Result<()> {
    let stream = UnixStream::connect("/run/inspection/clamd.sock").await?;
    exchange(stream, content).await
}

async fn exchange<S: AsyncRead + AsyncWrite + Unpin>(
    mut stream: S,
    content: &[u8],
) -> Result<()> {
    stream.write_all(b"zINSTREAM\0").await?;
    for chunk in content.chunks(64 * 1024) {
        stream.write_u32(u32::try_from(chunk.len())?).await?;
        stream.write_all(chunk).await?;
    }
    stream.write_u32(0).await?;
    stream.flush().await?;
    // Require one complete response and EOF. Do not retain diagnostic text.
    let mut reply = Vec::with_capacity(12);
    stream.take(12).read_to_end(&mut reply).await?;
    ensure!(reply == b"stream: OK\0", "Upload scan rejected");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn chunks_are_network_order_and_only_exact_clean_replies_pass()
    -> Result<()> {
        for verdict in [
            b"stream: OK\0".as_slice(),
            b"",
            b"stream: OK",
            b"stream: OK\0!",
            b"stream: test FOUND\0",
            b"stream: ERROR\0",
        ] {
            let (mut peer, client) = tokio::io::duplex(128);
            let request = vec![42u8; 65537];
            let responder = async {
                let mut header = [0; 10];
                peer.read_exact(&mut header).await?;
                assert_eq!(&header, b"zINSTREAM\0");
                for size in [65536, 1] {
                    assert_eq!(peer.read_u32().await?, size);
                    let mut block = vec![0; usize::try_from(size)?];
                    peer.read_exact(&mut block).await?;
                    assert!(block.iter().all(|b| *b == 42));
                }
                assert_eq!(peer.read_u32().await?, 0);
                peer.write_all(verdict).await?;
                peer.shutdown().await?;
                Ok::<_, anyhow::Error>(())
            };
            let (server, result) =
                tokio::join!(responder, exchange(client, &request));
            server?;
            assert_eq!(result.is_ok(), verdict == b"stream: OK\0");
        }
        Ok(())
    }
}
