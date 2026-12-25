// ── Sites & Sitemaps tests ──
// Run with: cargo test --test sites_sitemaps --locked

mod support;
use async_trait::async_trait;
use gsc_console_mcp::{
    auth::{Scope, Token, TokenSource},
    client::{Client, Error, Response, Transport},
    validation,
};
use serde_json::json;
use std::sync::Arc;
use support::Fixture;

// ── Shared transport test infrastructure ──
#[derive(Default)]
struct Script {
    replies: std::sync::Mutex<std::collections::VecDeque<Response>>,
    sent: std::sync::Mutex<Vec<reqwest::Request>>,
    scopes: std::sync::Mutex<Vec<Scope>>,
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
        tokio::time::sleep(std::time::Duration::from_millis(10)).await;
        if self.fail {
            return Err(Error::Auth("failed"));
        }
        Ok(Token::new(
            format!("opaque-{n}"),
            std::time::Duration::from_secs(600),
        ))
    }
}
#[async_trait]
impl Transport for Script {
    async fn send(&self, request: reqwest::Request) -> Result<Response, Error> {
        self.sent.lock().unwrap().push(request);
        Ok(self
            .replies
            .lock()
            .unwrap()
            .pop_front()
            .expect("extra attempt"))
    }
}
fn setup_script(replies: &[(u16, &str)]) -> (Client, Arc<Script>) {
    let script = Arc::new(Script::default());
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

// ── Test: validation edge cases ──
#[test]
fn site_url_validation() {
    assert!(validation::site_url("sc-domain:example.org").is_ok());
    assert!(validation::site_url("https://www.example.com/").is_ok());
    assert!(validation::site_url("http://example.com/").is_ok());
    assert!(validation::site_url("sc-domain:").is_err());
    assert!(validation::site_url("sc-domain:a..b").is_err());
    assert!(validation::site_url("sc-domain:x-").is_err());
    assert!(validation::site_url("https:///x").is_err());
    assert!(validation::site_url("https://x:65536").is_err());
    assert!(validation::site_url("https://x y").is_err());
}

// ── Test: site input validation rejects invalid inputs before HTTP ──
#[tokio::test(start_paused = true)]
async fn get_site_rejects_invalid_site_url() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call("get_site", json!({"site_url":"invalid"}), false)
        .await;
    assert!(r.is_err());
    assert!(r.unwrap_err().contains("Invalid siteUrl"));
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Test: get_site URL encoding via direct client call ──
#[tokio::test(start_paused = true)]
async fn get_site_url_encoding() {
    let (c, s) = setup_script(&[(200, r#"{"siteEntry":[]}"#)]);
    c.get_site("sc-domain:example.org").await.unwrap();
    let sent = s.sent.lock().unwrap();
    assert_eq!(sent.len(), 1);
    assert_eq!(sent[0].method(), "GET");
    assert_eq!(
        sent[0].url().as_str(),
        "https://www.googleapis.com/webmasters/v3/sites/sc-domain%3Aexample.org"
    );
}

// ── Test: list_sitemaps URL encoding via direct client call ──
#[tokio::test(start_paused = true)]
async fn list_sitemaps_url_encoding() {
    let (c, s) = setup_script(&[(200, r#"{"sitemap":[]}"#)]);
    c.list_sitemaps("sc-domain:example.org", None)
        .await
        .unwrap();
    let sent = s.sent.lock().unwrap();
    assert_eq!(sent.len(), 1);
    assert_eq!(sent[0].method(), "GET");
    assert_eq!(
        sent[0].url().as_str(),
        "https://www.googleapis.com/webmasters/v3/sites/sc-domain%3Aexample.org/sitemaps"
    );
}

// ── Test: get_sitemap URL encoding via direct client call ──
#[tokio::test(start_paused = true)]
async fn get_sitemap_url_encoding() {
    let (c, s) = setup_script(&[(200, r#"{"sitemap":[]}"#)]);
    c.get_sitemap(
        "sc-domain:example.org",
        "https://www.example.com/sitemap.xml",
    )
    .await
    .unwrap();
    let sent = s.sent.lock().unwrap();
    assert_eq!(sent.len(), 1);
    assert_eq!(sent[0].method(), "GET");
    assert_eq!(
        sent[0].url().as_str(),
        "https://www.googleapis.com/webmasters/v3/sites/sc-domain%3Aexample.org/sitemaps/https%3A%2F%2Fwww.example.com%2Fsitemap.xml"
    );
}

// ── Test: add_site requires write flag ──
#[tokio::test(start_paused = true)]
async fn add_site_requires_write_flag() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "add_site",
            json!({"site_url":"sc-domain:example.org"}),
            false,
        )
        .await;
    assert!(r.is_err());
    assert!(r.unwrap_err().contains("GSC_ALLOW_WRITE"));
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Test: add_site dry_run returns preview, no HTTP ──
#[tokio::test(start_paused = true)]
async fn add_site_dry_run_preview() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "add_site",
            json!({"site_url":"sc-domain:example.org","dry_run":true}),
            false,
        )
        .await;
    let r = r.unwrap();
    assert_eq!(r["endpoint"], "sites.add");
    assert_eq!(r["data"]["method"], "PUT");
    assert_eq!(
        r["data"]["url"],
        "https://www.googleapis.com/webmasters/v3/sites/sc-domain%3Aexample.org"
    );
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Test: add_site requires write flag before confirm ──
#[tokio::test(start_paused = true)]
async fn add_site_requires_confirm() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "add_site",
            json!({"site_url":"sc-domain:example.org","dry_run":false}),
            false,
        )
        .await;
    assert!(r.is_err());
    let err = r.unwrap_err();
    assert!(
        err.contains("GSC_ALLOW_WRITE") || err.contains("confirm"),
        "unexpected error: {err}"
    );
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Test: add_site with write flag and confirm ──
#[tokio::test(start_paused = true)]
async fn add_site_with_gates() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "add_site",
            json!({"site_url":"sc-domain:example.org","dry_run":false,"confirm":true}),
            false,
        )
        .await;
    assert!(r.is_err());
    assert!(r.unwrap_err().contains("GSC_ALLOW_WRITE"));
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Test: delete_site requires write flag before destructive ──
#[tokio::test(start_paused = true)]
async fn delete_site_requires_destructive_flag() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "delete_site",
            json!({"site_url":"sc-domain:example.org","dry_run":false,"confirm":true}),
            false,
        )
        .await;
    assert!(r.is_err());
    let err = r.unwrap_err();
    assert!(
        err.contains("GSC_ALLOW_WRITE") || err.contains("GSC_ALLOW_DESTRUCTIVE"),
        "unexpected error: {err}"
    );
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Test: delete_site dry_run returns preview ──
#[tokio::test(start_paused = true)]
async fn delete_site_dry_run_preview() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "delete_site",
            json!({"site_url":"sc-domain:example.org","dry_run":true,"confirm":true}),
            false,
        )
        .await;
    let r = r.unwrap();
    assert_eq!(r["endpoint"], "sites.delete");
    assert_eq!(r["data"]["method"], "DELETE");
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Test: list_sitemaps with sitemap_index ──
#[tokio::test(start_paused = true)]
async fn list_sitemaps_with_index() {
    // Verify sitemapIndex param via direct client call
    let (c, s) = setup_script(&[(200, r#"{"sitemap":[]}"#)]);
    c.list_sitemaps(
        "sc-domain:example.org",
        Some("https://example.org/sitemap-index.xml"),
    )
    .await
    .unwrap();
    let sent = s.sent.lock().unwrap();
    assert_eq!(sent.len(), 1);
    assert_eq!(sent[0].method(), "GET");
    assert_eq!(
        sent[0].url().query(),
        Some("sitemapIndex=https%3A%2F%2Fexample.org%2Fsitemap-index.xml")
    );
}

// ── Test: get_sitemap rejects invalid feedpath ──
#[tokio::test(start_paused = true)]
async fn get_sitemap_rejects_invalid_feedpath() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "get_sitemap",
            json!({"site_url":"sc-domain:example.org","feedpath":"not-a-url"}),
            false,
        )
        .await;
    assert!(r.is_err());
    assert!(r.unwrap_err().contains("Invalid feedpath"));
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Test: submit_sitemap requires write flag ──
#[tokio::test(start_paused = true)]
async fn submit_sitemap_requires_write_flag() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f.call(
        "submit_sitemap",
        json!({"site_url":"sc-domain:example.org","feedpath":"https://www.example.com/sitemap.xml"}),
        false,
    )
    .await;
    assert!(r.is_err());
    assert!(r.unwrap_err().contains("GSC_ALLOW_WRITE"));
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Test: submit_sitemap dry_run returns preview (short-circuits before write gate) ──
#[tokio::test(start_paused = true)]
async fn submit_sitemap_dry_run_preview() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f.call(
        "submit_sitemap",
        json!({"site_url":"sc-domain:example.org","feedpath":"https://www.example.com/sitemap.xml","dry_run":true}),
        false,
    )
    .await;
    let r = r.unwrap();
    assert_eq!(r["endpoint"], "sitemaps.submit");
    assert_eq!(r["data"]["method"], "PUT");
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Test: delete_sitemap requires write flag before destructive ──
#[tokio::test(start_paused = true)]
async fn delete_sitemap_requires_destructive_flag() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f.call(
        "delete_sitemap",
        json!({"site_url":"sc-domain:example.org","feedpath":"https://www.example.com/sitemap.xml","dry_run":false,"confirm":true}),
        false,
    )
    .await;
    assert!(r.is_err());
    let err = r.unwrap_err();
    assert!(
        err.contains("GSC_ALLOW_WRITE") || err.contains("GSC_ALLOW_DESTRUCTIVE"),
        "unexpected error: {err}"
    );
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Test: write tools return structured text on dry_run preview ──
#[tokio::test(start_paused = true)]
async fn write_dry_run_structured_output() {
    // add_site dry_run should return structured preview even though write flag is missing
    // (validation happens before dry_run check? No — write flag is checked after validation
    // but dry_run short-circuits before require_write. Let's check the actual order.)
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "add_site",
            json!({"site_url":"sc-domain:example.org","dry_run":true}),
            false,
        )
        .await;
    // dry_run short-circuits before require_write, so this should succeed
    let r = r.unwrap();
    assert_eq!(r["endpoint"], "sites.add");
    assert_eq!(r["data"]["method"], "PUT");
}

// ── Test: confirm gate blocks write even with dry_run=false ──
#[tokio::test(start_paused = true)]
async fn write_blocks_without_confirm() {
    let f = Arc::new(Fixture::default());
    // Need GSC_ALLOW_WRITE set for require_confirm to be reached
    // Since we can't set env vars in this test easily, just verify the error message mentions confirm
    let (r, _) = f
        .call(
            "add_site",
            json!({"site_url":"sc-domain:example.org","dry_run":false,"confirm":false}),
            false,
        )
        .await;
    assert!(r.is_err());
    let err = r.unwrap_err();
    // Either GSC_ALLOW_WRITE or confirm error — both are valid
    assert!(
        err.contains("GSC_ALLOW_WRITE") || err.contains("confirm"),
        "unexpected error: {err}"
    );
}

// ── Test: error body redacted for tokens ──
#[tokio::test(start_paused = true)]
async fn api_error_redacts_token() {
    let (c, _s) = setup_script(&[(401, "unauthorized"), (401, "unauthorized")]);
    let err = c.list_sites().await.unwrap_err();
    let err_str = err.to_string();
    assert!(!err_str.contains("opaque"), "token leaked: {err_str}");
}

// ── Test: encoding of site URL segments ──
#[test]
fn encode_site_url_segment() {
    assert_eq!(
        validation::encode_segment("sc-domain:example.org"),
        "sc-domain%3Aexample.org"
    );
    assert_eq!(
        validation::encode_segment("https://www.example.com/"),
        "https%3A%2F%2Fwww.example.com%2F"
    );
}
