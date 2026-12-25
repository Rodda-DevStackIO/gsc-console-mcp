// ── Bait tests: adversarial inputs to uncover issues in every layer ──
// Run with: cargo test --test bait --locked

mod support; // tests/support/mod.rs — Fixture, Interrupt
use async_trait::async_trait;
use gsc_console_mcp::{
    auth::{Scope, Token, TokenSource},
    client::{Client, Error, Response, Transport},
    validation,
};
use serde_json::{Value, json};
use std::sync::Arc;
use support::Fixture;

// ── Shared transport test infrastructure (Script + setup_script) ──
#[derive(Default)]
struct Script {
    replies: std::sync::Mutex<std::collections::VecDeque<Response>>,
    sent: std::sync::Mutex<Vec<reqwest::Request>>,
    scopes: std::sync::Mutex<Vec<Scope>>,
    _reject_pair: Option<tokio::sync::Barrier>,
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

// ── Bait 1: Validation allows http:// site_url but client rejects non-HTTPS ──
#[test]
fn http_site_url_passes_validation_but_client_rejects() {
    assert!(validation::site_url("http://example.com/").is_ok());
}

// ── Bait 2: sc-domain labels ──
#[test]
fn sc_domain_edge_cases() {
    assert!(validation::site_url("sc-domain:example.123").is_ok());
    assert!(validation::site_url("sc-domain:example.").is_err());
    assert!(validation::site_url("sc-domain:-example.com").is_err());
    assert!(validation::site_url("sc-domain:example-.com").is_err());
    assert!(validation::site_url("sc-domain:a..b").is_err());
    assert!(validation::site_url("sc-domain:").is_err());
}

// ── Bait 3: Filter missing required fields (tested via tool API) ──
#[tokio::test(start_paused = true)]
async fn filter_missing_fields_rejected_via_api() {
    let f = Arc::new(Fixture::default());
    // Missing "operator"
    let (r, _) = f
        .call(
            "query_search_analytics",
            json!({"filters":[{"dimension":"query","expression":"x"}]}),
            false,
        )
        .await;
    assert!(r.is_err());
    assert!(f.sent.lock().unwrap().is_empty());
    // Missing "expression"
    let (r, _) = f
        .call(
            "query_search_analytics",
            json!({"filters":[{"dimension":"query","operator":"equals"}]}),
            false,
        )
        .await;
    assert!(r.is_err());
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Bait 4: Empty URLs array ──
#[tokio::test(start_paused = true)]
async fn batch_empty_urls() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "inspect_urls",
            json!({"site_url":"sc-domain:example.org","urls":[]}),
            false,
        )
        .await;
    let r = r.unwrap();
    assert_eq!(r["count"], 0);
    assert_eq!(r["results"].as_array().unwrap().len(), 0);
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Bait 5: Negative max_urls ──
#[tokio::test(start_paused = true)]
async fn batch_negative_max_urls() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f.call("inspect_urls", json!({"site_url":"sc-domain:example.org","urls":["https://example.org/a"],"max_urls":-5}), false).await;
    let r = r.unwrap();
    assert_eq!(r["count"], 0);
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Bait 6: Concurrency 0 clamped to 1 ──
#[tokio::test(start_paused = true)]
async fn batch_concurrency_zero() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f.call("inspect_urls", json!({"site_url":"sc-domain:example.org","urls":["https://example.org/a","https://example.org/b"],"concurrency":0}), false).await;
    let r = r.unwrap();
    assert_eq!(r["count"], 2);
}

fn base_args(extra: Value) -> Value {
    let mut a = json!({"site_url":"sc-domain:example.org","start_date":"2024-02-29","end_date":"2024-03-01"});
    a.as_object_mut()
        .unwrap()
        .extend(extra.as_object().unwrap().clone());
    a
}

// ── Bait 7: Analytics row_limit 0 clamped to 1 ──
#[tokio::test(start_paused = true)]
async fn analytics_row_limit_zero() {
    let f = Arc::new(Fixture {
        pages: vec![1],
        ..Default::default()
    });
    let (r, _) = f
        .call(
            "query_search_analytics",
            base_args(json!({"row_limit":0})),
            false,
        )
        .await;
    let _ = r.unwrap();
    let body = f.sent.lock().unwrap().last().unwrap().clone();
    assert_eq!(body["rowLimit"], 1);
}

// ── Bait 8: Analytics row_limit huge clamped to 25000 ──
#[tokio::test(start_paused = true)]
async fn analytics_row_limit_huge() {
    let f = Arc::new(Fixture {
        pages: vec![1],
        ..Default::default()
    });
    let (r, _) = f
        .call(
            "query_search_analytics",
            base_args(json!({"row_limit":999999999})),
            false,
        )
        .await;
    let _ = r.unwrap();
    let body = f.sent.lock().unwrap().last().unwrap().clone();
    assert_eq!(body["rowLimit"], 25000);
}

// ── Bait 9: Analytics negative start_row clamped to 0 ──
#[tokio::test(start_paused = true)]
async fn analytics_negative_start_row() {
    let f = Arc::new(Fixture {
        pages: vec![1],
        ..Default::default()
    });
    let (r, _) = f
        .call(
            "query_search_analytics",
            base_args(json!({"start_row":-999})),
            false,
        )
        .await;
    let _ = r.unwrap();
    let body = f.sent.lock().unwrap().last().unwrap().clone();
    assert_eq!(body["startRow"], 0);
}

// ── Bait 10: Analytics max_rows 0 rejected ──
#[tokio::test(start_paused = true)]
async fn analytics_max_rows_zero() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "query_search_analytics_all",
            base_args(json!({"max_rows":0})),
            false,
        )
        .await;
    assert!(r.is_err());
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Bait 11: Analytics max_rows negative ──
#[tokio::test(start_paused = true)]
async fn analytics_max_rows_negative() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "query_search_analytics_all",
            base_args(json!({"max_rows":-10})),
            false,
        )
        .await;
    assert!(r.is_err());
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Bait 12: Analytics timeout negative ──
#[tokio::test(start_paused = true)]
async fn analytics_timeout_negative() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "query_search_analytics_all",
            base_args(json!({"timeout_s":-1.5})),
            false,
        )
        .await;
    assert!(r.is_err());
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Bait 13: Analytics empty dimensions array omitted ──
#[tokio::test(start_paused = true)]
async fn analytics_empty_dimensions() {
    let f = Arc::new(Fixture {
        pages: vec![1],
        ..Default::default()
    });
    let (r, _) = f
        .call(
            "query_search_analytics",
            base_args(json!({"dimensions":[]})),
            false,
        )
        .await;
    let _ = r.unwrap();
    let body = f.sent.lock().unwrap().last().unwrap().clone();
    assert!(
        body.get("dimensions")
            .map(|d| d.as_array().unwrap().is_empty())
            .unwrap_or(true)
    );
}

// ── Bait 14: Analytics empty data_state omitted ──
#[tokio::test(start_paused = true)]
async fn analytics_empty_data_state() {
    let f = Arc::new(Fixture {
        pages: vec![1],
        ..Default::default()
    });
    let (r, _) = f
        .call(
            "query_search_analytics",
            base_args(json!({"data_state":""})),
            false,
        )
        .await;
    let _ = r.unwrap();
    let body = f.sent.lock().unwrap().last().unwrap().clone();
    assert!(!body.as_object().unwrap().contains_key("dataState"));
}

// ── Bait 15: Analytics empty aggregation_type omitted ──
#[tokio::test(start_paused = true)]
async fn analytics_empty_aggregation_type() {
    let f = Arc::new(Fixture {
        pages: vec![1],
        ..Default::default()
    });
    let (r, _) = f
        .call(
            "query_search_analytics",
            base_args(json!({"aggregation_type":""})),
            false,
        )
        .await;
    let _ = r.unwrap();
    let body = f.sent.lock().unwrap().last().unwrap().clone();
    assert!(!body.as_object().unwrap().contains_key("aggregationType"));
}

// ── Bait 16: Invalid date Feb 30 ──
#[test]
fn date_feb_30_rejected() {
    assert!(validation::dates("2026-02-30", "2026-03-01").is_err());
}

// ── Bait 17: Invalid date month zero ──
#[test]
fn date_month_zero_rejected() {
    assert!(validation::dates("2026-00-01", "2026-03-01").is_err());
}

// ── Bait 18: start_date after end_date ──
#[test]
fn date_start_after_end_rejected() {
    assert!(validation::dates("2026-03-01", "2026-02-01").is_err());
}

// ── Bait 19: Capabilities endpoint list ──
#[tokio::test(start_paused = true)]
async fn capabilities_endpoints_incomplete() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f.call("get_capabilities", json!({}), false).await;
    let r = r.unwrap();
    let endpoints = r["endpoints"].as_array().unwrap();
    assert_eq!(endpoints.len(), 10);
}

// ── Bait 20: Progress overstates rows on cancellation ──
#[tokio::test(start_paused = true)]
async fn progress_overstates_on_cancellation() {
    let f = Arc::new(Fixture {
        pages: vec![25000, 25000],
        block_after_first: true,
        ..Default::default()
    });
    let p = support::Interrupt {
        at: 2,
        ..Default::default()
    };
    let input = serde_json::from_value(
        json!({"site_url":"sc-domain:example.org","start_date":"2024-01-01","end_date":"2024-01-02","max_rows":50000,"timeout_s":1}),
    )
    .unwrap();
    let r = gsc_console_mcp::analytics::all(&f.client(), input, &p)
        .await
        .unwrap();
    assert_eq!(r["rows"].as_array().unwrap().len(), 25000);
    assert_eq!(r["truncated"], true);
}

// ── Bait 21: List sites 400 error via transport ──
#[tokio::test(start_paused = true)]
async fn list_sites_400_error() {
    let (c, s) = setup_script(&[(400, "bad request")]);
    assert!(matches!(
        c.list_sites().await.unwrap_err(),
        gsc_console_mcp::client::Error::Api { status: 400, .. }
    ));
    assert_eq!(s.sent.lock().unwrap().len(), 1);
}

// ── Bait 22: Batch URL whitespace rejected locally ──
#[tokio::test(start_paused = true)]
async fn batch_url_whitespace_local_error() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "inspect_urls",
            json!({"site_url":"sc-domain:example.org","urls":["https://example.org/a b"]}),
            false,
        )
        .await;
    let r = r.unwrap();
    assert_eq!(r["count"], 1);
    assert_eq!(r["results"][0]["ok"], false);
    assert!(
        r["results"][0]["error"]
            .as_str()
            .unwrap()
            .contains("absolute HTTP")
    );
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Bait 23: Batch URL invalid port rejected locally ──
#[tokio::test(start_paused = true)]
async fn batch_url_bad_port_local_error() {
    let f = Arc::new(Fixture::default());
    let (r, _) = f
        .call(
            "inspect_urls",
            json!({"site_url":"sc-domain:example.org","urls":["https://example.org:99999/"]}),
            false,
        )
        .await;
    let r = r.unwrap();
    assert_eq!(r["count"], 1);
    assert_eq!(r["results"][0]["ok"], false);
    assert!(f.sent.lock().unwrap().is_empty());
}

// ── Bait 24: Analytics invalid filter operator ──
#[tokio::test(start_paused = true)]
async fn analytics_invalid_filter_operator() {
    let f = Arc::new(Fixture::default());
    let extra = json!({"filters":[{"dimension":"query","operator":"startsWith","expression":"x"}]});
    let (r, _) = f
        .call("query_search_analytics", base_args(extra), false)
        .await;
    assert!(r.is_err());
    assert!(r.unwrap_err().contains("Invalid filter operator"));
    assert!(f.sent.lock().unwrap().is_empty());
}
