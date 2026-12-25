use async_trait::async_trait;
use gsc_console_mcp::{
    auth::{Scope, ServiceAccount, Token, TokenSource},
    client::*,
};
use serde_json::json;
use std::{
    collections::VecDeque,
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::{sync::Barrier, time::Instant};

// TestReadTools::test_list_sites_roundtrip, TestToolSurface::test_google_error_preserves_session[400,403]
// TestRetriesAndErrors::test_retries_500_then_succeeds
#[tokio::test(start_paused = true)]
async fn offline_session() {
    use gsc_console_mcp::{Diagnostics, Server};
    use rmcp::ServiceExt;
    use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
    let (client, script) = setup(
        Script::default(),
        &[
            (400, "bad"),
            (403, "denied"),
            (500, ""),
            (200, r#"{"siteEntry":[]}"#),
        ],
    );
    let server = Server::with_client(
        Diagnostics {
            credentials_path_set: true,
            allow_write: false,
            allow_destructive: false,
        },
        client,
    );
    let (stream, peer) = tokio::io::duplex(8192);
    let task =
        tokio::spawn(async move { server.serve(stream).await.unwrap().waiting().await.unwrap() });
    let mut peer = BufReader::new(peer);
    peer.write_all(concat!(
        r#"{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"offline","version":"1"}}}"#,"\n",
        r#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#,"\n"
    ).as_bytes()).await.unwrap();
    peer.read_line(&mut String::new()).await.unwrap();
    for id in 2..=4 {
        let call = json!({"jsonrpc":"2.0","id":id,"method":"tools/call","params":{"name":"list_sites","arguments":{}}});
        peer.write_all(format!("{call}\n").as_bytes())
            .await
            .unwrap();
        let mut line = String::new();
        peer.read_line(&mut line).await.unwrap();
        let reply: serde_json::Value = serde_json::from_str(&line).unwrap();
        assert_eq!(reply["id"], id);
        let result = &reply["result"];
        let text = result["content"][0]["text"].as_str().unwrap();
        if id < 4 {
            assert_eq!(result["isError"], true);
            assert!(text.contains(if id == 2 { "400: bad" } else { "403: denied" }));
        } else {
            assert_eq!(
                result["structuredContent"],
                json!({"endpoint":"sites.list","data":{"siteEntry":[]}})
            );
            assert_eq!(
                serde_json::from_str::<serde_json::Value>(text).unwrap(),
                result["structuredContent"]
            );
        }
    }
    assert_eq!(script.sent.lock().unwrap().len(), 4);
    drop(peer);
    task.await.unwrap();
}

// TestRetriesAndErrors::test_retries_are_capped
#[tokio::test(start_paused = true)]
async fn capped_and_cancelled_backoff() {
    let (c, s) = setup(Script::default(), &[(503, "down"); 5]);
    assert!(c.list_sites().await.is_err());
    assert_eq!(s.sent.lock().unwrap().len(), 4);
    assert!(
        tokio::time::timeout(Duration::from_millis(100), c.list_sites())
            .await
            .is_err()
    );
    tokio::time::advance(Duration::from_secs(10)).await;
    assert_eq!(s.sent.lock().unwrap().len(), 5);
}

#[derive(Default)]
struct Script {
    replies: Mutex<VecDeque<Response>>,
    sent: Mutex<Vec<reqwest::Request>>,
    scopes: Mutex<Vec<Scope>>,
    reject_pair: Option<Barrier>,
    fail: bool,
}

#[async_trait]
impl TokenSource for Script {
    async fn mint(&self, scope: Scope) -> Result<Token, Error> {
        let n = {
            let mut scopes = self.scopes.lock().unwrap();
            scopes.push(scope);
            scopes.len()
        };
        tokio::time::sleep(Duration::from_millis(10)).await;
        if self.fail {
            return Err(Error::Auth("failed"));
        }
        Ok(Token::new(format!("opaque-{n}"), Duration::from_secs(600)))
    }
}
#[async_trait]
impl Transport for Script {
    async fn send(&self, request: reqwest::Request) -> Result<Response, Error> {
        let first = request.headers()["authorization"] == "Bearer opaque-1";
        self.sent.lock().unwrap().push(request);
        if first && let Some(barrier) = &self.reject_pair {
            barrier.wait().await;
        }
        Ok(self
            .replies
            .lock()
            .unwrap()
            .pop_front()
            .expect("extra attempt"))
    }
}
fn setup(script: Script, replies: &[(u16, &str)]) -> (Client, Arc<Script>) {
    let script = Arc::new(script);
    script
        .replies
        .lock()
        .unwrap()
        .extend(replies.iter().map(|&(status, body)| Response {
            status,
            body: body.into(),
        }));
    (Client::new(script.clone(), script.clone()), script)
}

// TestSites::test_list_sites_hits_sites_endpoint, test_list_sites_sends_bearer_header
// TestLoadCredentials::test_readonly_scopes, test_write_scopes
#[tokio::test(start_paused = true)]
async fn sites_and_scoped_requests() {
    let (c, s) = setup(
        Script::default(),
        &[
            (200, r#"{"siteEntry":[{"siteUrl":"sc-domain:x"}]}"#),
            (204, ""),
            (200, "{}"),
            (200, "{}"),
        ],
    );
    assert_eq!(
        serde_json::to_value(c.list_sites().await.unwrap()).unwrap(),
        json!({"endpoint":"sites.list","data":{"siteEntry":[{"siteUrl":"sc-domain:x"}]}})
    );
    let mut req = Request::new(
        reqwest::Method::PUT,
        "https://www.googleapis.com/webmasters/v3/sites/x",
    );
    req.params.insert("q".into(), "a & b".into());
    req.json = Some(json!({"x":true}));
    assert!(c.execute(Scope::Write, &req).await.unwrap().is_empty());
    c.list_sites().await.unwrap();
    c.execute(Scope::Write, &req).await.unwrap();
    assert_eq!(
        Scope::Read.url(),
        "https://www.googleapis.com/auth/webmasters.readonly"
    );
    assert_eq!(
        Scope::Write.url(),
        "https://www.googleapis.com/auth/webmasters"
    );
    assert_eq!(*s.scopes.lock().unwrap(), [Scope::Read, Scope::Write]);
    let sent = s.sent.lock().unwrap();
    assert_eq!(sent[0].method(), "GET");
    assert_eq!(
        sent[0].url().as_str(),
        "https://www.googleapis.com/webmasters/v3/sites"
    );
    assert!(sent[0].body().is_none());
    assert_eq!(sent[1].url().query(), Some("q=a+%26+b"));
    assert_eq!(
        sent[1].body().unwrap().as_bytes().unwrap(),
        br#"{"x":true}"#
    );
    for (i, r) in sent.iter().enumerate() {
        assert_eq!(
            r.headers()["authorization"],
            format!("Bearer opaque-{}", 1 + i % 2)
        );
    }
}

// test_malformed_key_is_config_error[null,[],{},{], test_directory_instead_of_key_is_config_error
// TestLoadCredentials::test_missing_path_raises_with_fix_it_message, test_missing_env_path_raises
#[tokio::test]
async fn keys_fail_locally() {
    let dir = std::env::temp_dir().join(format!("gsc-keys-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let path = dir.join("key");
    for (source, msg) in [
        (None, "GSC_CREDENTIALS_PATH"),
        (Some(dir.clone()), "Cannot read"),
        (Some(path.clone()), "not found"),
    ] {
        let err = ServiceAccount::new(source)
            .mint(Scope::Read)
            .await
            .err()
            .unwrap();
        assert!(err.to_string().contains(msg), "{err}");
    }
    for text in [
        "null",
        "[]",
        "{}",
        "{",
        r#"{"type":"authorized_user","private_key":"secret","client_email":"x","token_uri":"https://oauth2.googleapis.com/token"}"#,
        r#"{"type":"service_account","private_key":"secret","client_email":"x","token_uri":"https://oauth2.googleapis.com/token"}"#,
    ] {
        std::fs::write(&path, text).unwrap();
        let err = ServiceAccount::new(Some(path.clone()))
            .mint(Scope::Read)
            .await
            .err()
            .unwrap();
        assert!(
            err.to_string().contains("Cannot parse") && !err.to_string().contains("secret"),
            "{err}"
        );
    }
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(dir).unwrap();
}

// test_two_inflight_requests_rejected_for_same_token_share_refresh
// test_expiry_and_401_refresh_off_event_loop[False,True], test_single_401_refreshes_and_retries
#[tokio::test(start_paused = true)]
async fn shared_refresh_and_expiry() {
    let (c, s) = setup(
        Script {
            reject_pair: Some(Barrier::new(2)),
            ..Default::default()
        },
        &[(401, ""), (401, ""), (200, "{}"), (200, "{}"), (200, "{}")],
    );
    let (a, b) = tokio::join!(c.list_sites(), c.list_sites());
    a.unwrap();
    b.unwrap();
    tokio::time::advance(Duration::from_secs(601)).await;
    c.list_sites().await.unwrap();
    assert_eq!(s.scopes.lock().unwrap().len(), 3);
    let sent = s.sent.lock().unwrap();
    for (r, n) in sent.iter().zip([1, 1, 2, 2, 3]) {
        assert_eq!(r.headers()["authorization"], format!("Bearer opaque-{n}"));
    }
}

#[tokio::test(start_paused = true)]
async fn second_401_evicts_replacement_without_another_replay() {
    let (client, script) = setup(Script::default(), &[(401, ""), (401, ""), (200, "{}")]);
    assert!(matches!(
        client.list_sites().await,
        Err(Error::Api { status: 401, .. })
    ));
    assert_eq!(script.sent.lock().unwrap().len(), 2);
    assert_eq!(script.scopes.lock().unwrap().len(), 2);

    client.list_sites().await.unwrap();
    let sent = script.sent.lock().unwrap();
    assert_eq!(sent.len(), 3);
    assert_eq!(sent[2].headers()["authorization"], "Bearer opaque-3");
}

// test_cancelled_waiters_do_not_retry_failed_refresh
#[tokio::test(start_paused = true)]
async fn cancellation_drops_waiters() {
    let (c, s) = setup(
        Script {
            fail: true,
            ..Default::default()
        },
        &[],
    );
    let (leader, waiting) = tokio::join!(
        c.list_sites(),
        tokio::time::timeout(Duration::from_millis(1), c.list_sites())
    );
    assert!(leader.is_err() && waiting.is_err());
    assert_eq!(s.scopes.lock().unwrap().len(), 1);
    assert!(s.sent.lock().unwrap().is_empty());
}

// test_retry_budget_spans_429_all_server_errors_and_refresh, test_persistent_error_raises_gsc_api_error_with_body
#[tokio::test(start_paused = true)]
async fn retry_budget() {
    let (c, s) = setup(
        Script::default(),
        &[(429, ""), (501, ""), (401, ""), (599, ""), (503, "busy")],
    );
    let start = Instant::now();
    let err = c.list_sites().await.unwrap_err();
    assert!(err.to_string().contains("HTTP 503: busy"));
    assert_eq!(start.elapsed(), Duration::from_millis(3520));
    assert_eq!(s.scopes.lock().unwrap().len(), 2);
}

// test_unexpected_response_preserves_context[302-{},200-<html>,200-[],200-null], test_no_retry_on_4xx
#[tokio::test(start_paused = true)]
async fn unexpected_response() {
    for (status, body) in [
        (302, "{}"),
        (200, "<html>"),
        (200, "[]"),
        (200, "null"),
        (403, "denied"),
    ] {
        let (c, _) = setup(Script::default(), &[(status, body)]);
        assert_eq!(
            c.list_sites().await.unwrap_err().to_string(),
            format!("GET https://www.googleapis.com/webmasters/v3/sites → HTTP {status}: {body}")
        );
    }
    let (c, _) = setup(Script::default(), &[(401, ""), (401, "Bearer opaque-2")]);
    let err = c.list_sites().await.unwrap_err().to_string();
    assert!(err.contains("401") && !err.contains("opaque"));
}
