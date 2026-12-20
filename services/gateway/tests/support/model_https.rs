//! Exercise production TLS, authentication and parsing with simulated DNS.
use std::io::{BufRead as _, BufReader};
use std::path::Path;
use std::process::{Child, Command, Stdio};

use super::*;
use crate::application::usecases::embedding::tests::fixture_plan;
use crate::application::usecases::vault::envelope::{
    aes_key, open_text, seal,
};

const HOST: &str = "mistral.example.org";

#[derive(Deserialize)]
struct Peer {
    address: IpAddr,
    port: u16,
    ca_pem: String,
}

struct Answers(Vec<SocketAddr>);

#[async_trait::async_trait]
impl Resolve for Answers {
    async fn lookup(
        &self,
        _host: &str,
        _port: u16,
    ) -> Result<Vec<SocketAddr>> {
        Ok(self.0.clone())
    }
}

fn launch() -> Result<(Child, Peer, ClientIdentities)> {
    use std::os::unix::fs::DirBuilderExt;

    let directory = Path::new("/tmp").join(uuid::Uuid::new_v4().to_string());
    std::fs::DirBuilder::new().mode(0o700).create(&directory)?;
    let result = launch_in(&directory);
    std::fs::remove_dir_all(directory)?;
    result
}

fn launch_in(directory: &Path) -> Result<(Child, Peer, ClientIdentities)> {
    // Bazel runs tests at the workspace root of the runfiles tree.
    let mut child = Command::new("./services/gateway/model_tls_peer")
        .env("TMPDIR", directory)
        .stdout(Stdio::piped())
        .spawn()?;
    let mut metadata = String::new();
    let pipe = child.stdout.take().context("Missing fixture output")?;
    BufReader::new(pipe).read_line(&mut metadata)?;
    let peer = serde_json::from_str(&metadata)
        .context("Fixture initialization failed")?;
    Ok((child, peer, ClientIdentities::load(directory)?))
}

fn credential(value: &[u8]) -> Result<PrivateText> {
    let key = aes_key(&[42; 32])?;
    open_text(&key, b"fixture", seal(&key, b"fixture", value)?)
}

struct ClientIdentities {
    trusted: PrivateText,
    wrong_name: PrivateText,
    untrusted: PrivateText,
}

impl ClientIdentities {
    fn load(directory: &Path) -> Result<Self> {
        let read = |filename: &str| -> Result<PrivateText> {
            let path = directory.join(filename);
            let bytes =
                secrecy::zeroize::Zeroizing::new(std::fs::read(&path)?);
            std::fs::remove_file(path)?;
            credential(&bytes)
        };
        Ok(Self {
            trusted: read("trusted-client.pem")?,
            wrong_name: read("foreign-client.pem")?,
            untrusted: read("unknown-ca-client.pem")?,
        })
    }
}

impl Peer {
    fn transport(&self, host: &str, trusted: bool) -> Result<ModelHttp> {
        let routes = json!([{"host":host,"port":self.port,"tenant":"acme","address":self.address,
            "ca_pem":trusted.then_some(&self.ca_pem)}]);
        let mut transport =
            ModelHttp::new(None, None, Some(&routes.to_string()))?;
        transport.resolve =
            Box::new(Answers(vec![SocketAddr::new(self.address, self.port)]));
        Ok(transport)
    }

    fn connection(&self, host: &str, prefix: &str) -> ProviderConnection {
        ProviderConnection {
            id: "chat".into(),
            provider: "mistral".into(),
            protocol: "mistral_chat".into(),
            endpoint: format!("https://{host}:{}/{prefix}", self.port),
            auth: Authentication::Bearer,
            credential: uuid::Uuid::new_v4().to_string(),
        }
    }

    async fn authentication(
        &self,
        clients: &ClientIdentities,
        http: &ModelHttp,
        plan: &ModelPlan,
        input: &Value,
    ) -> Result<()> {
        let basic = credential(b"user:pass")?;
        let key = credential(b"recorded")?;
        let wrong = credential(b"user:wrong")?;
        for (scheme, prefix, valid, invalid) in [
            (Authentication::Basic, "basic", &basic, &wrong),
            (Authentication::ApiKey, "apikey", &key, &wrong),
            (
                Authentication::Mtls,
                "mutual",
                &clients.trusted,
                &clients.wrong_name,
            ),
        ] {
            let mut connection = self.connection(HOST, prefix);
            connection.auth = scheme;
            let models = http.probe("acme", &connection, valid, true).await?;
            assert_eq!(models.pointer("/0/id"), Some(&json!("small")));
            let result = http
                .remote("acme", plan, &connection, valid, input.clone())
                .await?;
            assert_eq!(result.output, json!({"text":"answer"}));
            assert!(
                http.probe("acme", &connection, invalid, false)
                    .await
                    .is_err()
            );
            assert!(
                http.remote("acme", plan, &connection, invalid, input.clone())
                    .await
                    .is_err()
            );
        }
        let mut mutual = self.connection(HOST, "mutual");
        assert!(http.probe("acme", &mutual, &key, false).await.is_err());
        mutual.auth = Authentication::Mtls;
        assert!(
            http.probe("acme", &mutual, &clients.untrusted, false)
                .await
                .is_err()
        );
        assert!(http.probe("acme", &mutual, &key, false).await.is_err());
        // A failed client handshake must not poison later authorized calls.
        http.probe("acme", &mutual, &clients.trusted, false).await?;
        Ok(())
    }

    async fn verify(&self, clients: &ClientIdentities) -> Result<()> {
        let mut http = self.transport(HOST, true)?;
        let connection = self.connection(HOST, "v1");
        let value = credential(b"recorded")?;
        let models = http.probe("acme", &connection, &value, true).await?;
        assert_eq!(
            models,
            json!([{"id":"small","capabilities":["completion_chat"],"context":null}])
        );
        let plan = fixture_plan()?;
        let request = json!({"messages":[{"role":"user","content":"question"}],"max_tokens":15,"temperature":0.0});
        self.authentication(clients, &http, &plan, &request).await?;
        let answer = http
            .remote("acme", &plan, &connection, &value, request)
            .await?;
        assert_eq!(answer.output, json!({"text":"answer"}));
        assert_eq!(answer.usage.tokens, Some(7));
        assert!(
            http.probe("foreign", &connection, &value, false)
                .await
                .is_err()
        );
        assert!(
            http.probe("acme", &connection, &credential(b"wrong")?, false)
                .await
                .is_err()
        );
        assert!(
            http.probe(
                "acme",
                &self.connection(HOST, "redirect"),
                &value,
                false
            )
            .await
            .is_err()
        );
        assert!(
            self.transport(HOST, false)?
                .probe("acme", &connection, &value, false)
                .await
                .is_err()
        );
        let other = "other.example.org";
        assert!(
            self.transport(other, true)?
                .probe("acme", &self.connection(other, "v1"), &value, false)
                .await
                .is_err()
        );
        http.resolve = Box::new(Answers(vec![
            SocketAddr::new(self.address, self.port),
            SocketAddr::new("169.254.169.254".parse()?, self.port),
        ]));
        assert!(
            http.probe("acme", &connection, &value, false)
                .await
                .is_err()
        );
        Ok(())
    }
}

#[tokio::test]
async fn private_mistral_requires_pinned_tls_authority_and_authorization()
-> Result<()> {
    let (mut child, peer, clients) =
        tokio::task::spawn_blocking(launch).await??;
    let result = peer.verify(&clients).await;
    tokio::task::spawn_blocking(move || -> Result<()> {
        if child.try_wait()?.is_none() {
            child.kill()?;
        }
        child.wait()?;
        Ok(())
    })
    .await??;
    result
}
