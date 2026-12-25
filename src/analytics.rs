use crate::{
    Progress,
    auth::Scope,
    client::{Client, Request, SITES},
    validation,
};
use reqwest::Method;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::time::Duration;
use tokio::time::Instant;

pub const ENDPOINT: &str = "searchanalytics.query";
pub const PAGE_SIZE: usize = 25_000;
pub const MAX_ROWS: i64 = 100_000;
pub const TIMEOUT: f64 = 120.;
pub const OPERATORS: [&str; 6] = [
    "contains",
    "equals",
    "notContains",
    "notEquals",
    "includingRegex",
    "excludingRegex",
];

#[derive(Deserialize, Serialize)]
struct Filter {
    dimension: String,
    operator: String,
    expression: String,
}

#[derive(Deserialize)]
struct Query {
    site_url: String,
    start_date: String,
    end_date: String,
    dimensions: Option<Vec<String>>,
    #[serde(default = "web")]
    search_type: String,
    filters: Option<Vec<Filter>>,
}
fn web() -> String {
    "web".into()
}

#[derive(Deserialize)]
pub struct Page {
    #[serde(flatten)]
    query: Query,
    aggregation_type: Option<String>,
    data_state: Option<String>,
    #[serde(default = "page_size")]
    row_limit: i64,
    #[serde(default)]
    start_row: i64,
}
fn page_size() -> i64 {
    PAGE_SIZE as i64
}

#[derive(Deserialize)]
pub struct Export {
    #[serde(flatten)]
    query: Query,
    #[serde(default = "max_rows")]
    max_rows: i64,
    #[serde(default = "timeout")]
    timeout_s: f64,
}
fn max_rows() -> i64 {
    MAX_ROWS
}
fn timeout() -> f64 {
    TIMEOUT
}

impl Query {
    fn request(self) -> Result<Request, String> {
        validation::site_url(&self.site_url)?;
        validation::dates(&self.start_date, &self.end_date)?;
        let mut body =
            json!({"startDate":self.start_date,"endDate":self.end_date,"type":self.search_type});
        if let Some(d) = self.dimensions.filter(|d| !d.is_empty()) {
            body["dimensions"] = json!(d);
        }
        if let Some(filters) = self.filters.filter(|f| !f.is_empty()) {
            let mut groups = vec![];
            for filter in filters {
                if !OPERATORS.contains(&filter.operator.as_str()) {
                    return Err("Invalid filter operator".into());
                }
                groups.push(json!({"filters":[filter]}));
            }
            body["dimensionFilterGroups"] = Value::Array(groups);
        }
        let site = validation::encode_segment(&self.site_url);
        let mut req = Request::new(
            Method::POST,
            format!("{SITES}/{site}/searchAnalytics/query"),
        );
        req.json = Some(body);
        Ok(req)
    }
}

pub async fn page(client: &Client, input: Page) -> Result<Value, String> {
    let mut request = input.query.request()?;
    let body = request.json.as_mut().unwrap();
    body["rowLimit"] = json!(input.row_limit.clamp(1, page_size()));
    body["startRow"] = json!(input.start_row.max(0));
    for (key, value) in [
        ("aggregationType", input.aggregation_type),
        ("dataState", input.data_state),
    ] {
        if let Some(s) = value.filter(|s| !s.is_empty()) {
            body[key] = Value::String(s)
        }
    }
    let data = client
        .execute(Scope::Read, &request)
        .await
        .map_err(|e| e.to_string())?;
    Ok(json!({"endpoint":ENDPOINT,"data":data}))
}

pub async fn all(client: &Client, input: Export, progress: &dyn Progress) -> Result<Value, String> {
    let mut request = input.query.request()?;
    let cap = usize::try_from(input.max_rows)
        .ok()
        .filter(|&n| n > 0)
        .ok_or("max_rows must be a positive integer")?;
    validation::timeout(input.timeout_s)?;
    let start = Instant::now();
    let deadline = Duration::try_from_secs_f64(input.timeout_s)
        .ok()
        .and_then(|d| start.checked_add(d));
    let mut rows = vec![];
    let mut pages = 0;
    let mut truncated = true;
    let fetch = async {
        while rows.len() < cap {
            let limit = PAGE_SIZE.min(cap - rows.len());
            let body = request.json.as_mut().unwrap();
            body["rowLimit"] = json!(limit);
            body["startRow"] = json!(rows.len());
            let mut data = client
                .execute(Scope::Read, &request)
                .await
                .map_err(|e| e.to_string())?;
            let mut page = match data.remove("rows") {
                Some(Value::Array(page)) => page,
                None => vec![],
                _ => return Err("Expected an array of analytics rows".to_owned()),
            };
            page.truncate(limit);
            let short = page.len() < limit;
            rows.append(&mut page);
            pages += 1;
            // Commit first, then report — cancellation between commit and report
            // still yields correct final row count in the response.
            progress.report(pages, rows.len()).await;
            if short {
                truncated = false;
                break;
            }
            if input.timeout_s == 0.0 || deadline.is_some_and(|d| Instant::now() >= d) {
                break;
            }
        }
        Ok::<_, String>(())
    };
    let budget = async {
        if let Some(d) = deadline
            && input.timeout_s > 0.0
        {
            tokio::time::sleep_until(d).await
        } else {
            std::future::pending::<()>().await
        }
    };
    tokio::select! {
        biased;
        _=progress.cancelled()=>{},
        _=budget=>{},
        result=fetch=>result?,
    }
    let mut result = json!({"endpoint":ENDPOINT,"pages_fetched":pages,"truncated":truncated});
    result["rows"] = Value::Array(rows);
    Ok(result)
}
