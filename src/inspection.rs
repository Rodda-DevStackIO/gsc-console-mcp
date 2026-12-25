use crate::{
    Progress,
    auth::Scope,
    client::{Client, Request},
    validation,
};
use futures_util::{StreamExt, stream};
use reqwest::Method;
use serde::Deserialize;
use serde_json::{Value, json};

pub const ENDPOINT: &str = "urlInspection.index.inspect";
pub const MAX_URLS: i64 = 50;
pub const CONCURRENCY: i64 = 10;
const HARD_CAP: usize = 200;
const LANGUAGE: &str = "en-US";

#[derive(Deserialize)]
pub struct Single {
    site_url: String,
    inspection_url: String,
    #[serde(default = "language")]
    language_code: String,
}
fn language() -> String {
    LANGUAGE.into()
}

#[derive(Deserialize)]
pub struct Batch {
    site_url: String,
    urls: Vec<String>,
    #[serde(default = "max_urls")]
    max_urls: i64,
    #[serde(default = "concurrency")]
    concurrency: i64,
}
fn max_urls() -> i64 {
    MAX_URLS
}
fn concurrency() -> i64 {
    CONCURRENCY
}

async fn inspect(client: &Client, site: &str, url: &str, language: &str) -> Result<Value, String> {
    let mut req = Request::new(
        Method::POST,
        "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect",
    );
    req.json = Some(json!({"siteUrl":site,"inspectionUrl":url,"languageCode":language}));
    let mut data = client
        .execute(Scope::Read, &req)
        .await
        .map_err(|e| e.to_string())?;
    Ok(data
        .remove("inspectionResult")
        .unwrap_or(Value::Object(data)))
}

pub async fn single(client: &Client, input: Single) -> Result<Value, String> {
    validation::site_url(&input.site_url)?;
    if !validation::is_http_url(&input.inspection_url) {
        return Err(format!(
            "Invalid inspection_url '{}': expected a fully-qualified URL (https://…).",
            input.inspection_url
        ));
    }
    let data = inspect(
        client,
        &input.site_url,
        &input.inspection_url,
        &input.language_code,
    )
    .await?;
    Ok(json!({"endpoint":ENDPOINT,"data":data}))
}

pub async fn batch(
    client: &Client,
    input: Batch,
    progress: &dyn Progress,
) -> Result<Value, String> {
    validation::site_url(&input.site_url)?;
    let requested = input.urls.len();
    if requested > HARD_CAP {
        return Err(format!(
            "Refusing to inspect {requested} URLs in one call — hard cap is {HARD_CAP}. Chunk the list and call inspect_urls per chunk (quota: 2,000 inspections/day/property)."
        ));
    }
    let total = requested.min(input.max_urls.max(0) as usize);
    let site = &input.site_url;
    let mut results = Vec::with_capacity(total);
    // Futures belong to this stream. Dropping it cancels active HTTP and discards queued URLs.
    let mut jobs = stream::iter(input.urls.into_iter().take(total))
        .map(|url| async move {
            let result = if validation::is_http_url(&url) {
                inspect(client, site, &url, LANGUAGE).await
            } else {
                Err("Expected an absolute HTTP or HTTPS URL".to_owned())
            };
            match result {
                Ok(data) => json!({"url":url,"ok":true,"inspection":data}),
                Err(error) => json!({"url":url,"ok":false,"error":error}),
            }
        })
        .buffer_unordered(input.concurrency.clamp(1, CONCURRENCY) as usize);
    let run = async {
        while let Some(entry) = jobs.next().await {
            results.push(entry);
            progress.report(results.len(), total).await;
        }
    };
    let cancelled = tokio::select! {
        biased;
        _=progress.cancelled()=>true,
        _=run=>false,
    };
    let mut result =
        json!({"endpoint":ENDPOINT,"count":results.len(),"truncated":cancelled || total<requested});
    result["results"] = Value::Array(results);
    Ok(result)
}
