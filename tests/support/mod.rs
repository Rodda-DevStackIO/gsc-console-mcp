use async_trait::async_trait;
use gsc_console_mcp::{
    Diagnostics, Server,
    auth::{Scope, Token, TokenSource},
    client::*,
};
use rmcp::ServiceExt;
use serde_json::{Value, json};
use std::{
    sync::{
        Arc, Mutex,
        atomic::{AtomicUsize, Ordering::SeqCst},
    },
    time::Duration,
};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};

#[allow(dead_code)]
#[derive(Default)]
pub struct Interrupt {
    pub at: usize,
    pub timeout: bool,
    pub stop: tokio::sync::Notify,
}
#[async_trait]
impl gsc_console_mcp::Progress for Interrupt {
    async fn cancelled(&self) {
        self.stop.notified().await
    }
    async fn report(&self, done: usize, _total: usize) {
        if done == self.at {
            if !self.timeout {
                self.stop.notify_one()
            }
            std::future::pending::<()>().await;
        }
    }
}

#[derive(Default)]
pub struct Fixture {
    pub sent: Mutex<Vec<Value>>,
    pub active: AtomicUsize,
    pub peak: AtomicUsize,
    pub pages: Vec<usize>,
    pub block_after_first: bool,
    pub blocked: tokio::sync::Notify,
    pub network_error: bool,
}

struct Active<'a>(&'a AtomicUsize);
impl Drop for Active<'_> {
    fn drop(&mut self) {
        self.0.fetch_sub(1, SeqCst);
    }
}

#[async_trait]
impl TokenSource for Fixture {
    async fn mint(&self, scope: Scope) -> Result<Token, Error> {
        assert_eq!(scope, Scope::Read);
        Ok(Token::new("offline".into(), Duration::from_secs(600)))
    }
}
#[async_trait]
impl Transport for Fixture {
    async fn send(&self, req: reqwest::Request) -> Result<Response, Error> {
        assert_eq!(req.method(), "POST");
        let body: Value = serde_json::from_slice(req.body().unwrap().as_bytes().unwrap()).unwrap();
        let n = {
            let mut sent = self.sent.lock().unwrap();
            sent.push(body.clone());
            sent.len()
        };
        self.peak
            .fetch_max(self.active.fetch_add(1, SeqCst) + 1, SeqCst);
        let _guard = Active(&self.active);
        tokio::task::yield_now().await;
        if self.block_after_first && n > 1 {
            self.blocked.notify_one();
            std::future::pending::<()>().await;
        }
        if self.network_error {
            return Err(Error::Network);
        }
        let (status, data) = if body.get("rowLimit").is_some() {
            assert_eq!(
                req.url().as_str(),
                "https://www.googleapis.com/webmasters/v3/sites/sc-domain%3Aexample.org/searchAnalytics/query"
            );
            let size = self.pages.get(n - 1).copied().unwrap_or_default();
            (200, json!({"rows":vec![json!({"page":n});size]}))
        } else {
            assert_eq!(
                req.url().as_str(),
                "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"
            );
            match body["inspectionUrl"].as_str().unwrap() {
                "https://example.org/bad" => (400, json!("invalid")),
                "https://example.org/fail" => (500, json!("oops")),
                "https://example.org/raw" => (200, json!({"raw":true})),
                _ => (200, json!({"inspectionResult":{"verdict":"PASS"}})),
            }
        };
        Ok(Response {
            status,
            body: data.to_string(),
        })
    }
}

impl Fixture {
    pub fn client(self: &Arc<Self>) -> Client {
        Client::new(self.clone(), self.clone())
    }
    pub async fn call(
        self: &Arc<Self>,
        name: &str,
        args: Value,
        cancel: bool,
    ) -> (Result<Value, String>, Vec<(usize, usize)>) {
        let server = Server::with_client(
            Diagnostics {
                credentials_path_set: true,
                allow_write: false,
                allow_destructive: false,
            },
            self.client(),
        );
        let (stream, peer) = tokio::io::duplex(65536);
        let task =
            tokio::spawn(
                async move { server.serve(stream).await.unwrap().waiting().await.unwrap() },
            );
        let mut peer = BufReader::new(peer);
        let call = json!({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":name,"arguments":args,"_meta":{"progressToken":"track"}}});
        peer.write_all(concat!(
            r#"{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"offline","version":"1"}}}"#,"\n",
            r#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#,"\n"
        ).as_bytes()).await.unwrap();
        peer.read_line(&mut String::new()).await.unwrap();
        peer.write_all(format!("{call}\n").as_bytes())
            .await
            .unwrap();
        let mut events = vec![];
        let result = loop {
            let mut line = String::new();
            tokio::time::timeout(Duration::from_secs(150), peer.read_line(&mut line))
                .await
                .unwrap()
                .unwrap();
            let reply: Value = serde_json::from_str(&line).unwrap();
            if reply["method"] == "notifications/progress" {
                let p = &reply["params"];
                assert_eq!(p["progressToken"], "track");
                events.push((
                    p["progress"].as_f64().unwrap() as usize,
                    p["total"].as_f64().unwrap() as usize,
                ));
                if cancel && events.len() == 1 {
                    // rmcp suppresses the cancelled response. Synchronize with a new request.
                    tokio::time::timeout(Duration::from_secs(1), self.blocked.notified())
                        .await
                        .unwrap();
                    peer.write_all(b"{\"jsonrpc\":\"2.0\",\"method\":\"notifications/cancelled\",\"params\":{\"requestId\":2,\"reason\":\"stop\"}}\n").await.unwrap();
                    peer.write_all(b"{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"ping\"}\n")
                        .await
                        .unwrap();
                }
                continue;
            }
            if cancel {
                assert_eq!(reply["id"], 3);
                assert_eq!(reply["result"], json!({}));
                assert_eq!(self.active.load(SeqCst), 0);
                break Ok(Value::Null);
            }
            assert_eq!(reply["id"], 2);
            assert!(reply.get("error").is_none(), "{reply}");
            let result = &reply["result"];
            let text = result["content"][0]["text"].as_str().unwrap();
            if result["isError"] == true {
                break Err(text.to_owned());
            }
            assert_eq!(
                serde_json::from_str::<Value>(text).unwrap(),
                result["structuredContent"]
            );
            break Ok(result["structuredContent"].clone());
        };
        drop(peer);
        task.await.unwrap();
        assert_eq!(self.active.load(SeqCst), 0);
        (result, events)
    }
}
