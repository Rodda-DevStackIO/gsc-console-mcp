mod support;
use serde_json::{Value, json};
use std::sync::{Arc, atomic::Ordering::SeqCst};
use support::Fixture;
const ONE: &str = "inspect_url";
const MANY: &str = "inspect_urls";
const SITE: &str = "sc-domain:example.org";
fn batch(n: usize) -> Value {
    json!({"site_url":SITE,"urls":(0..n).map(|i|format!("https://example.org/{i}")).collect::<Vec<_>>()})
}

// cases.json lines 51-53: URL, body, language, API error
#[tokio::test(start_paused = true)]
async fn single() {
    let f = Arc::new(Fixture::default());
    for (suffix, lang) in [("a", "en-US"), ("raw", "de"), ("bad", "en-US")] {
        let url = format!("https://example.org/{suffix}");
        let mut a = json!({"site_url":SITE,"inspection_url":url});
        if lang == "de" {
            a["language_code"] = json!(lang)
        }
        let r = f.call(ONE, a, false).await.0;
        assert_eq!(
            f.sent.lock().unwrap().last().unwrap(),
            &json!({"siteUrl":SITE,"inspectionUrl":url,"languageCode":lang})
        );
        if suffix == "bad" {
            assert!(r.unwrap_err().contains("400"));
            continue;
        }
        let data = if suffix == "raw" {
            json!({"raw":true})
        } else {
            json!({"verdict":"PASS"})
        };
        assert_eq!(
            r.unwrap(),
            json!({"endpoint":"urlInspection.index.inspect","data":data})
        );
    }
}

// cases.json lines 29-31,54-55,57-59: bounds, shape, progress, peak in-flight HTTP
#[tokio::test(start_paused = true)]
async fn limits() {
    for (n, max, concurrency, count, peak) in [
        (200, 200, 3, 200, 3),
        (200, 200, 200, 200, 10),
        (12, 50, 3, 12, 3),
        (2, 50, 0, 2, 1),
        (60, 50, 10, 50, 10),
        (200, -1, 2, 0, 0),
        (0, 50, 10, 0, 0),
    ] {
        let f = Arc::new(Fixture::default());
        let mut a = batch(n);
        if max != 50 {
            a["max_urls"] = json!(max)
        }
        if concurrency != 10 {
            a["concurrency"] = json!(concurrency)
        }
        let (r, e) = f.call(MANY, a, false).await;
        let r = r.unwrap();
        assert_eq!(r["endpoint"], "urlInspection.index.inspect");
        assert_eq!(r["count"], count);
        assert_eq!(r["truncated"], count < n);
        assert_eq!(f.sent.lock().unwrap().len(), count);
        assert_eq!(f.peak.load(SeqCst), peak);
        assert_eq!(e, (1..=count).map(|i| (i, count)).collect::<Vec<_>>());
        let entries = r["results"].as_array().unwrap();
        assert_eq!(entries.len(), count);
        for url in batch(count)["urls"].as_array().unwrap() {
            assert!(
                entries.contains(&json!({"url":url,"ok":true,"inspection":{"verdict":"PASS"}}))
            );
        }
    }
    let f = Arc::new(Fixture::default());
    assert!(
        f.call(MANY, batch(201), false)
            .await
            .0
            .unwrap_err()
            .contains("200")
    );
    assert!(f.sent.lock().unwrap().is_empty());
}

// cases.json lines 32,56: malformed URLs local, 500 isolated after retries
#[tokio::test(start_paused = true)]
async fn mixed() {
    let f = Arc::new(Fixture::default());
    let urls = [
        "",
        "relative",
        "ftp://example.org",
        "https:///path",
        "https://[",
        "https://bad host/",
        "https://example.org:99999/",
        "https://example.org:abc",
        "https://example.org/fail",
        "https://example.org/ok",
    ];
    let (r, e) = f
        .call(MANY, json!({"site_url":SITE,"urls":urls}), false)
        .await;
    let r = r.unwrap();
    assert_eq!(r["count"], 10);
    assert_eq!(r["truncated"], false);
    assert_eq!(e, (1..=10).map(|i| (i, 10)).collect::<Vec<_>>());
    for url in urls {
        let row = r["results"]
            .as_array()
            .unwrap()
            .iter()
            .find(|x| x["url"] == url)
            .unwrap();
        assert_eq!(row["ok"], url.ends_with("/ok"));
        if row["ok"] == false {
            assert!(
                row["error"]
                    .as_str()
                    .unwrap()
                    .contains(if url.ends_with("/fail") {
                        "oops"
                    } else {
                        "absolute HTTP"
                    })
            );
        }
    }
    assert_eq!(f.sent.lock().unwrap().len(), 5);
}

#[tokio::test(start_paused = true)]
async fn interrupt_progress() {
    // cases.json line 33: completed entry survives, no queued siblings start
    let f = Arc::new(Fixture {
        block_after_first: true,
        ..Default::default()
    });
    let mut a = batch(5);
    a["concurrency"] = json!(2);
    let p = support::Interrupt {
        at: 1,
        ..Default::default()
    };
    let r = gsc_console_mcp::inspection::batch(&f.client(), serde_json::from_value(a).unwrap(), &p)
        .await
        .unwrap();
    assert_eq!(
        r["results"],
        json!([{"url":"https://example.org/0","ok":true,"inspection":{"verdict":"PASS"}}])
    );
    assert_eq!(r["count"], 1);
    assert_eq!(r["truncated"], true);
    assert_eq!(f.sent.lock().unwrap().len(), 2);
    assert_eq!(f.active.load(SeqCst), 0);
}

#[tokio::test(start_paused = true)]
async fn wire_cancellation() {
    let f = Arc::new(Fixture {
        block_after_first: true,
        ..Default::default()
    });
    let (r, e) = f.call(MANY, batch(50), true).await;
    let r = r.unwrap();
    assert_eq!(r["count"], 1);
    assert_eq!(r["truncated"], true);
    assert_eq!(e, [(1, 50)]);
    assert!(f.sent.lock().unwrap().len() <= 11);
}
