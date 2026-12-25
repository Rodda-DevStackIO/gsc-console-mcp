mod support;
use serde_json::{Value, json};
use std::sync::Arc;
use support::Fixture;

#[test]
fn validation() {
    use gsc_console_mcp::validation::*;
    assert_eq!(
        encode_segment("https://x/a%?b=~é"),
        "https%3A%2F%2Fx%2Fa%25%3Fb%3D~%C3%A9"
    );
    for site in ["sc-domain:example.org", "http://[::1]:8080/", "HTTPS://x/"] {
        assert!(site_url(site).is_ok())
    }
    for site in [
        "sc-domain:a..b",
        "sc-domain:x-",
        "https:///x",
        "https:relative/path://example.org",
        "https://x:65536",
        "https://x:bad",
        "https://x y",
    ] {
        assert!(site_url(site).is_err())
    }
    assert!(dates("2000-02-29", "2000-02-29").is_ok());
    for invalid in [
        "1900-02-29",
        "2025-04-31",
        "2025-13-01",
        "0000-01-01",
        "2025-1-01",
        "20250101",
    ] {
        assert!(dates(invalid, "2030-01-01").is_err())
    }
}

const ONE: &str = "query_search_analytics";
const ALL: &str = "query_search_analytics_all";
fn args(extra: Value) -> Value {
    let mut a = json!({"site_url":"sc-domain:example.org","start_date":"2024-02-29","end_date":"2024-03-01"});
    a.as_object_mut()
        .unwrap()
        .extend(extra.as_object().unwrap().clone());
    a
}
fn pages(sizes: &[usize]) -> Arc<Fixture> {
    Arc::new(Fixture {
        pages: sizes.into(),
        ..Default::default()
    })
}

// cases.json lines 2-5: hourly regex fidelity, omission, upper/lower clamps
#[tokio::test(start_paused = true)]
async fn post_body() {
    let f = pages(&[3]);
    let filter = json!({"dimension":"query","operator":"includingRegex","expression":"^x.*"});
    let other = json!({"dimension":"page","operator":"equals","expression":"y"});
    let a = args(
        json!({"dimensions":["date","hour"],"filters":[filter,other],"data_state":"hourly_all","aggregation_type":"auto","row_limit":500,"start_row":500}),
    );
    let r = f.call(ONE, a, false).await.0.unwrap();
    assert_eq!(
        r,
        json!({"endpoint":"searchanalytics.query","data":{"rows":vec![json!({"page":1});3]}})
    );
    assert_eq!(
        f.sent.lock().unwrap()[0],
        json!({"startDate":"2024-02-29","endDate":"2024-03-01","type":"web","dimensions":["date","hour"],"dimensionFilterGroups":[{"filters":[filter]},{"filters":[other]}],"dataState":"hourly_all","aggregationType":"auto","rowLimit":500,"startRow":500})
    );
    for (limit, want) in [(99999, 25000), (-3, 1)] {
        f.call(
            ONE,
            args(json!({"row_limit":limit,"start_row":-1,"dimensions":null})),
            false,
        )
        .await
        .0
        .unwrap();
        assert_eq!(
            f.sent.lock().unwrap().last().unwrap(),
            &json!({"startDate":"2024-02-29","endDate":"2024-03-01","type":"web","rowLimit":want,"startRow":0})
        );
    }
}

// cases.json lines 6-9,11,60-62: merges, exhaustion, remaining limits, overfull, zero timeout
#[tokio::test(start_paused = true)]
async fn pagination() {
    for (sizes, extra, count, truncated) in [
        (vec![25000, 25000, 7], json!({}), 50007, false),
        (vec![25000, 5000], json!({"max_rows":30000}), 30000, true),
        (vec![0], json!({}), 0, false),
        (vec![25000], json!({"timeout_s":0}), 25000, true),
        (vec![25000, 0], json!({"max_rows":25001}), 25000, false),
        (vec![25000, 1], json!({"max_rows":25001}), 25001, true),
        (vec![25000, 5], json!({"max_rows":25001}), 25001, true),
        (vec![25000; 4], json!({}), 100000, true),
    ] {
        let f = pages(&sizes);
        let (r, events) = f.call(ALL, args(extra.clone()), false).await;
        let r = r.unwrap();
        assert_eq!(r["endpoint"], "searchanalytics.query");
        assert_eq!(r["pages_fetched"], sizes.len());
        assert_eq!(r["truncated"], truncated);
        let rows = r["rows"].as_array().unwrap();
        assert_eq!(rows.len(), count);
        let sent = f.sent.lock().unwrap();
        assert_eq!(sent.len(), sizes.len());
        assert_eq!(events.len(), sizes.len());
        for (i, b) in sent.iter().enumerate() {
            let offset = i * 25000;
            assert_eq!(b["startRow"], offset);
            assert_eq!(
                b["rowLimit"],
                25000.min(extra["max_rows"].as_u64().unwrap_or(100000) as usize - offset)
            );
            assert_eq!(events[i], (i + 1, count.min(offset + 25000)));
            if offset < count {
                assert_eq!(rows[offset]["page"], i + 1)
            }
        }
    }
}

// cases.json lines 63-70 (nonfinite values tested separately at the numeric boundary)
#[tokio::test(start_paused = true)]
async fn rejects_before_dispatch() {
    let f = pages(&[]);
    for extra in [
        json!({"max_rows":0}),
        json!({"max_rows":-1}),
        json!({"max_rows":1.5}),
        json!({"max_rows":true}),
        json!({"timeout_s":-1}),
        json!({"timeout_s":true}),
        json!({"start_date":"2023-02-29"}),
        json!({"start_date":"0000-01-01"}),
        json!({"end_date":"2024-2-31"}),
        json!({"end_date":"2024-02-28"}),
        json!({"site_url":"sc-domain:-bad"}),
        json!({"filters":[{"dimension":"x","operator":"bad","expression":"x"}]}),
    ] {
        assert!(
            f.call(ALL, args(extra.clone()), false).await.0.is_err(),
            "{extra}"
        );
    }
    assert!(f.sent.lock().unwrap().is_empty());
}

// cases.json lines 10,71,74: cancellation or deadline while waiting for second request
#[tokio::test(start_paused = true)]
async fn interrupt_pending_page() {
    for cancel in [true, false] {
        let f = Arc::new(Fixture {
            pages: vec![25000],
            block_after_first: true,
            ..Default::default()
        });
        let start = tokio::time::Instant::now();
        let (r, e) = f.call(ALL, args(json!({})), cancel).await;
        if !cancel {
            let r = r.unwrap();
            assert_eq!(r["truncated"], true);
            assert_eq!(r["pages_fetched"], 1);
            assert_eq!(r["rows"].as_array().unwrap().len(), 25000);
        }
        assert_eq!(e, [(1, 25000)]);
        assert_eq!(f.sent.lock().unwrap().len(), 2);
        assert_eq!(start.elapsed().as_secs(), if cancel { 0 } else { 120 });
    }
}

#[tokio::test(start_paused = true)]
async fn cancelled_request_retains_first_page() {
    let f = Arc::new(Fixture {
        pages: vec![25000],
        block_after_first: true,
        ..Default::default()
    });
    let p = support::Interrupt::default();
    let input = serde_json::from_value(args(json!({}))).unwrap();
    let client = f.client();
    let (r, ()) = tokio::join!(gsc_console_mcp::analytics::all(&client, input, &p), async {
        f.blocked.notified().await;
        p.stop.notify_one();
    });
    let r = r.unwrap();
    assert_eq!(r["truncated"], true);
    assert_eq!(r["pages_fetched"], 1);
    assert_eq!(r["rows"].as_array().unwrap().len(), 25000);
    assert_eq!(f.sent.lock().unwrap().len(), 2);
}

// cases.json lines 68-69: JSON cannot encode NaN or infinity
#[test]
fn nonfinite_timeout() {
    for t in [f64::NAN, f64::INFINITY] {
        assert!(gsc_console_mcp::validation::timeout(t).is_err());
    }
}

// cases.json lines 72-73: commit page before reporting progress, so pending
// progress still yields correct committed row count in the response
#[tokio::test(start_paused = true)]
async fn interrupt_progress() {
    for timeout in [true, false] {
        let f = pages(&[25000, 1]);
        let p = support::Interrupt {
            at: 2,
            timeout,
            ..Default::default()
        };
        let input = serde_json::from_value(args(json!({"timeout_s":1}))).unwrap();
        let r = gsc_console_mcp::analytics::all(&f.client(), input, &p)
            .await
            .unwrap();
        assert_eq!(r["truncated"], true);
        assert_eq!(r["pages_fetched"], 2);
        assert_eq!(r["rows"].as_array().unwrap().len(), 25001);
        assert_eq!(f.sent.lock().unwrap().len(), 2);
    }
}

// cases.json line 75: independent transport timeout stays an error
#[tokio::test(start_paused = true)]
async fn network_failure() {
    let f = Arc::new(Fixture {
        network_error: true,
        ..Default::default()
    });
    assert!(
        f.call(ALL, args(json!({})), false)
            .await
            .0
            .unwrap_err()
            .contains("network")
    );
}
