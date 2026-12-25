use std::{env, sync::Arc};

use crate::{
    Progress, analytics, auth,
    client::{Client, SITEMAPS, SITES},
    inspection,
    schemas::*,
    validation,
};
use rmcp::{
    RoleServer, ServerHandler,
    handler::server::router::tool::ToolRouter,
    model::{
        CallToolResult, ContentBlock, Implementation, JsonObject, ProgressNotificationParam,
        ServerCapabilities, ServerConfig,
    },
    service::RequestContext,
    tool, tool_handler, tool_router,
};
use serde_json::{Value, json};

const VERSION: &str = env!("CARGO_PKG_VERSION");

/// Session settings only. Diagnostics never need a key or a Google client.
pub struct Diagnostics {
    pub credentials_path_set: bool,
    pub allow_write: bool,
    pub allow_destructive: bool,
}

impl Diagnostics {
    pub fn from_env() -> Self {
        fn flag(name: &str) -> bool {
            env::var(name).is_ok_and(|s| {
                let value = s.trim();
                value == "1" || value.eq_ignore_ascii_case("true")
            })
        }
        Self {
            credentials_path_set: env::var_os("GSC_CREDENTIALS_PATH")
                .is_some_and(|p| !p.is_empty()),
            allow_write: flag("GSC_ALLOW_WRITE"),
            allow_destructive: flag("GSC_ALLOW_DESTRUCTIVE"),
        }
    }
}

pub struct Server {
    client: Client,
    diagnostics: Diagnostics,
    tool_router: ToolRouter<Self>,
}

#[async_trait::async_trait]
impl Progress for RequestContext<RoleServer> {
    async fn cancelled(&self) {
        self.ct.cancelled().await
    }
    async fn report(&self, done: usize, total: usize) {
        if let Some(token) = self.meta.get_progress_token() {
            let event = ProgressNotificationParam::new(token, done as f64).with_total(total as f64);
            let _ = self.peer.notify_progress(event).await;
        }
    }
}

fn decode<T: serde::de::DeserializeOwned>(args: JsonObject) -> Result<T, String> {
    serde_json::from_value(Value::Object(args)).map_err(|e| format!("Invalid arguments: {e}"))
}

fn response(result: Result<Value, String>) -> CallToolResult {
    match result {
        Ok(value) => CallToolResult::structured(value),
        Err(error) => CallToolResult::error(vec![ContentBlock::text(error)]),
    }
}

async fn cancellable(
    context: RequestContext<RoleServer>,
    work: impl Future<Output = Result<Value, String>>,
) -> CallToolResult {
    response(tokio::select! {
        biased;
        _=context.ct.cancelled()=>Err("Request cancelled".into()),
        result=work=>result,
    })
}

fn no_arguments() -> Arc<JsonObject> {
    schema(json!({"type": "object", "properties": {}}))
}

#[tool_router]
impl Server {
    pub fn new(diagnostics: Diagnostics) -> Self {
        Self::with_client(diagnostics, Client::from_env())
    }

    pub fn with_client(diagnostics: Diagnostics, client: Client) -> Self {
        Self {
            client,
            diagnostics,
            tool_router: Self::tool_router(),
        }
    }

    #[tool(
        title = "List Search Console properties",
        description = "GET /webmasters/v3/sites — all properties the signed-in account can access, with permission levels. Read-only.",
        annotations(read_only_hint = true, open_world_hint = true),
        input_schema = no_arguments(),
        output_schema = data_result("SiteResult")
    )]
    async fn list_sites(&self, context: RequestContext<RoleServer>) -> CallToolResult {
        cancellable(context, async {
            self.client
                .list_sites()
                .await
                .map(|r| json!(r))
                .map_err(|e| e.to_string())
        })
        .await
    }

    #[tool(
        title="Query search performance data",
        description="POST searchAnalytics.query — clicks/impressions/CTR/position grouped by any dimensions (query, page, country, device, date, hour, searchAppearance), all search types (web/image/video/news/discover/googleNews), filters (contains/equals/notContains/notEquals/includingRegex/excludingRegex), dataState all|final|hourly_all, one page up to 25,000 rows. Use query_search_analytics_all for full exports. Read-only.",
        annotations(read_only_hint=true,open_world_hint=true),
        input_schema=analytics_input(false),output_schema=data_result("AnalyticsResult")
    )]
    async fn query_search_analytics(
        &self,
        args: JsonObject,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        cancellable(context, async {
            analytics::page(&self.client, decode(args)?).await
        })
        .await
    }

    #[tool(
        title="Full paginated analytics export",
        description="Auto-paginates searchAnalytics.query (25,000-row pages) until data is exhausted or a cap stops it. Returns rows, a truncated flag and pages_fetched — truncated means the export stopped early (max_rows/timeout/cancellation), not that the data ended. Read-only.",
        annotations(read_only_hint=true,open_world_hint=true),
        input_schema=analytics_input(true),output_schema=export_result()
    )]
    async fn query_search_analytics_all(
        &self,
        args: JsonObject,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        response(async { analytics::all(&self.client, decode(args)?, &context).await }.await)
    }

    #[tool(
        title="Inspect one URL's index status",
        description="POST urlInspection/index:inspect — index verdict, coverage state, last crawl, page fetch state, robots state, Google vs user canonical, rich results for one URL under the property. Counts against the 2,000/day-per-property inspection quota. Read-only.",
        annotations(read_only_hint=true,open_world_hint=true),
        input_schema=single_input(),output_schema=data_result("InspectResult")
    )]
    async fn inspect_url(
        &self,
        args: JsonObject,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        cancellable(context, async {
            inspection::single(&self.client, decode(args)?).await
        })
        .await
    }

    #[tool(
        title="Batch-inspect up to 200 URLs",
        description="Concurrent batch over urlInspection/index:inspect (default 50 URLs, hard cap 200 per call, 10 concurrent). Per-URL failures are reported inside results and never fail the batch. Counts against the 2,000/day-per-property quota — chunk large lists. Read-only.",
        annotations(read_only_hint=true,open_world_hint=true),
        input_schema=batch_input(),output_schema=batch_result()
    )]
    async fn inspect_urls(
        &self,
        args: JsonObject,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        response(async { inspection::batch(&self.client, decode(args)?, &context).await }.await)
    }

    #[tool(
        title = "Get one site's details",
        description = "GET /webmasters/v3/sites/{siteUrl} — site details and permission level. Read-only.",
        annotations(read_only_hint = true, open_world_hint = true),
        input_schema = site_input(),
        output_schema = data_result("SiteResult")
    )]
    async fn get_site(
        &self,
        args: JsonObject,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        cancellable(context, async {
            let input: serde_json::Value = serde_json::from_value(Value::Object(args.clone()))
                .map_err(|e| format!("Invalid arguments: {e}"))?;
            let site_url = input["site_url"].as_str().ok_or("site_url is required")?;
            validation::site_url(site_url)?;
            self.client
                .get_site(site_url)
                .await
                .map(|r| json!(r))
                .map_err(|e| e.to_string())
        })
        .await
    }

    #[tool(
        title = "Add a site to Search Console",
        description = "PUT /webmasters/v3/sites/{siteUrl} — add a property. WRITE. Requires GSC_ALLOW_WRITE=true and confirm=true after user approval. dry_run=true previews the request. Idempotent.",
        annotations(read_only_hint = false, destructive_hint = false, idempotent_hint = true, open_world_hint = true),
        input_schema = site_write_input(),
        output_schema = data_result("SiteResult")
    )]
    async fn add_site(
        &self,
        args: JsonObject,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        cancellable(context, async {
            let input: serde_json::Value =
                serde_json::from_value(Value::Object(args.clone())).map_err(|e| format!("Invalid arguments: {e}"))?;
            let site_url = input["site_url"].as_str().ok_or("site_url is required")?;
            validation::site_url(site_url)?;
            let dry_run = input["dry_run"].as_bool().unwrap_or(false);
            let confirm = input["confirm"].as_bool().unwrap_or(false);
            if dry_run {
                return Ok(json!({
                    "endpoint": "sites.add",
                    "data": {"method": "PUT", "url": format!("{SITES}/{}", validation::encode_segment(site_url))}
                }));
            }
            auth::require_write(false)?;
            auth::require_confirm(confirm, "add_site", site_url)?;
            self.client
                .add_site(site_url)
                .await
                .map(|r| json!(r))
                .map_err(|e| e.to_string())
        })
        .await
    }

    #[tool(
        title = "Delete a site from Search Console",
        description = "DELETE /webmasters/v3/sites/{siteUrl} — delete a property. WRITE + DESTRUCTIVE. Requires GSC_ALLOW_WRITE=true AND GSC_ALLOW_DESTRUCTIVE=true and confirm=true after user approval. dry_run=true previews the request.",
        annotations(read_only_hint = false, destructive_hint = true, idempotent_hint = true, open_world_hint = true),
        input_schema = site_write_input(),
        output_schema = data_result("SiteResult")
    )]
    async fn delete_site(
        &self,
        args: JsonObject,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        cancellable(context, async {
            let input: serde_json::Value =
                serde_json::from_value(Value::Object(args.clone())).map_err(|e| format!("Invalid arguments: {e}"))?;
            let site_url = input["site_url"].as_str().ok_or("site_url is required")?;
            validation::site_url(site_url)?;
            let dry_run = input["dry_run"].as_bool().unwrap_or(false);
            let confirm = input["confirm"].as_bool().unwrap_or(false);
            if dry_run {
                return Ok(json!({
                    "endpoint": "sites.delete",
                    "data": {"method": "DELETE", "url": format!("{SITES}/{}", validation::encode_segment(site_url))}
                }));
            }
            auth::require_write(true)?;
            auth::require_confirm(confirm, "delete_site", site_url)?;
            self.client
                .delete_site(site_url)
                .await
                .map(|r| json!(r))
                .map_err(|e| e.to_string())
        })
        .await
    }

    #[tool(
        title = "List sitemaps for a property",
        description = "GET /webmasters/v3/sites/{siteUrl}/sitemaps — submitted sitemaps with status, URL counts, errors, warnings. Optional sitemapIndex lists a sitemap index's children. Read-only.",
        annotations(read_only_hint = true, open_world_hint = true),
        input_schema = sitemap_index_input(),
        output_schema = data_result("SiteResult")
    )]
    async fn list_sitemaps(
        &self,
        args: JsonObject,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        cancellable(context, async {
            let input: serde_json::Value = serde_json::from_value(Value::Object(args.clone()))
                .map_err(|e| format!("Invalid arguments: {e}"))?;
            let site_url = input["site_url"].as_str().ok_or("site_url is required")?;
            validation::site_url(site_url)?;
            let sitemap_index = input["sitemap_index"].as_str();
            self.client
                .list_sitemaps(site_url, sitemap_index)
                .await
                .map(|r| json!(r))
                .map_err(|e| e.to_string())
        })
        .await
    }

    #[tool(
        title = "Get one sitemap's details",
        description = "GET /webmasters/v3/sites/{siteUrl}/sitemaps/{feedpath} — processing status, last submitted/downloaded, errors, warnings. Read-only.",
        annotations(read_only_hint = true, open_world_hint = true),
        input_schema = sitemap_input(),
        output_schema = data_result("SiteResult")
    )]
    async fn get_sitemap(
        &self,
        args: JsonObject,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        cancellable(context, async {
            let input: serde_json::Value =
                serde_json::from_value(Value::Object(args.clone())).map_err(|e| format!("Invalid arguments: {e}"))?;
            let site_url = input["site_url"].as_str().ok_or("site_url is required")?;
            let feedpath = input["feedpath"].as_str().ok_or("feedpath is required")?;
            validation::site_url(site_url)?;
            if !validation::is_http_url(feedpath) {
                return Err(format!(
                    "Invalid feedpath '{feedpath}': expected the full sitemap URL, e.g. https://www.example.com/sitemap.xml"
                ));
            }
            self.client
                .get_sitemap(site_url, feedpath)
                .await
                .map(|r| json!(r))
                .map_err(|e| e.to_string())
        })
        .await
    }

    #[tool(
        title = "Submit or resubmit a sitemap",
        description = "PUT /webmasters/v3/sites/{siteUrl}/sitemaps/{feedpath} — submit a sitemap for processing. WRITE. Requires GSC_ALLOW_WRITE=true and confirm=true after user approval. Idempotent. dry_run=true previews the request.",
        annotations(read_only_hint = false, destructive_hint = false, idempotent_hint = true, open_world_hint = true),
        input_schema = sitemap_write_input(),
        output_schema = data_result("SiteResult")
    )]
    async fn submit_sitemap(
        &self,
        args: JsonObject,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        cancellable(context, async {
            let input: serde_json::Value =
                serde_json::from_value(Value::Object(args.clone())).map_err(|e| format!("Invalid arguments: {e}"))?;
            let site_url = input["site_url"].as_str().ok_or("site_url is required")?;
            let feedpath = input["feedpath"].as_str().ok_or("feedpath is required")?;
            validation::site_url(site_url)?;
            if !validation::is_http_url(feedpath) {
                return Err(format!(
                    "Invalid feedpath '{feedpath}': expected the full sitemap URL, e.g. https://www.example.com/sitemap.xml"
                ));
            }
            let dry_run = input["dry_run"].as_bool().unwrap_or(false);
            let confirm = input["confirm"].as_bool().unwrap_or(false);
            if dry_run {
                return Ok(json!({
                    "endpoint": "sitemaps.submit",
                    "data": {"method": "PUT", "url": format!("{SITEMAPS}/{}/sitemaps/{}", validation::encode_segment(site_url), validation::encode_segment(feedpath))}
                }));
            }
            auth::require_write(false)?;
            auth::require_confirm(confirm, "submit_sitemap", feedpath)?;
            self.client
                .submit_sitemap(site_url, feedpath)
                .await
                .map(|r| json!(r))
                .map_err(|e| e.to_string())
        })
        .await
    }

    #[tool(
        title = "Delete a sitemap",
        description = "DELETE /webmasters/v3/sites/{siteUrl}/sitemaps/{feedpath} — delete a sitemap. WRITE + DESTRUCTIVE. Requires GSC_ALLOW_WRITE=true AND GSC_ALLOW_DESTRUCTIVE=true and confirm=true after user approval. dry_run=true previews the request.",
        annotations(read_only_hint = false, destructive_hint = true, idempotent_hint = true, open_world_hint = true),
        input_schema = sitemap_write_input(),
        output_schema = data_result("SiteResult")
    )]
    async fn delete_sitemap(
        &self,
        args: JsonObject,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        cancellable(context, async {
            let input: serde_json::Value =
                serde_json::from_value(Value::Object(args.clone())).map_err(|e| format!("Invalid arguments: {e}"))?;
            let site_url = input["site_url"].as_str().ok_or("site_url is required")?;
            let feedpath = input["feedpath"].as_str().ok_or("feedpath is required")?;
            validation::site_url(site_url)?;
            if !validation::is_http_url(feedpath) {
                return Err(format!(
                    "Invalid feedpath '{feedpath}': expected the full sitemap URL, e.g. https://www.example.com/sitemap.xml"
                ));
            }
            let dry_run = input["dry_run"].as_bool().unwrap_or(false);
            let confirm = input["confirm"].as_bool().unwrap_or(false);
            if dry_run {
                return Ok(json!({
                    "endpoint": "sitemaps.delete",
                    "data": {"method": "DELETE", "url": format!("{SITEMAPS}/{}/sitemaps/{}", validation::encode_segment(site_url), validation::encode_segment(feedpath))}
                }));
            }
            auth::require_write(true)?;
            auth::require_confirm(confirm, "delete_sitemap", feedpath)?;
            self.client
                .delete_sitemap(site_url, feedpath)
                .await
                .map(|r| json!(r))
                .map_err(|e| e.to_string())
        })
        .await
    }

    #[tool(
        title = "Check local setup (no network)",
        description = "Local-only: auth mode, whether GSC_CREDENTIALS_PATH is set, write-gate states, version, tool count. Makes no API calls.",
        annotations(read_only_hint = true, open_world_hint = false),
        input_schema = no_arguments(),
        output_schema = schema(json!({
            "type": "object", "title": "LocalResult",
            "properties": {
                "auth_mode": {"type": "string"},
                "credentials_path_set": {"type": "boolean"},
                "allow_write": {"type": "boolean"},
                "allow_destructive": {"type": "boolean"},
                "version": {"type": "string"},
                "tool_count": {"type": "integer"}
            },
            "required": ["auth_mode", "credentials_path_set", "allow_write",
                         "allow_destructive", "version", "tool_count"]
        }))
    )]
    async fn doctor(&self) -> CallToolResult {
        CallToolResult::structured(json!({
            "auth_mode": "service_account",
            "credentials_path_set": self.diagnostics.credentials_path_set,
            "allow_write": self.diagnostics.allow_write,
            "allow_destructive": self.diagnostics.allow_destructive,
            "version": VERSION,
            "tool_count": self.tool_router.list_all().len()
        }))
    }

    #[tool(
        title = "Server capabilities and tool list",
        description = "Local-only (no network): tool names, covered Google API endpoints, auth mode and write-gate states.",
        annotations(read_only_hint = true, open_world_hint = false),
        input_schema = no_arguments(),
        output_schema = schema(json!({
            "type": "object", "title": "CapabilitiesResult",
            "properties": {
                "tools": {"type": "array", "items": {"type": "string"}},
                "auth": {"type": "object", "additionalProperties": true},
                "endpoints": {"type": "array", "items": {"type": "string"}}
            },
            "required": ["tools", "auth", "endpoints"]
        }))
    )]
    async fn get_capabilities(&self) -> CallToolResult {
        let mut tools: Vec<_> = self
            .tool_router
            .list_all()
            .into_iter()
            .map(|t| t.name)
            .collect();
        tools.sort();
        CallToolResult::structured(json!({
            "tools": tools,
            "auth": {
                "mode": "service_account",
                "credentials_path_set": self.diagnostics.credentials_path_set,
                "allow_write": self.diagnostics.allow_write,
                "allow_destructive": self.diagnostics.allow_destructive
            },
            "endpoints": ["sites.list","sites.get","sites.add","sites.delete","sitemaps.list","sitemaps.get","sitemaps.submit","sitemaps.delete",analytics::ENDPOINT,inspection::ENDPOINT]
        }))
    }
}

#[tool_handler]
impl ServerHandler for Server {
    fn get_info(&self) -> ServerConfig {
        ServerConfig::new(ServerCapabilities::builder().enable_tools().build())
            .with_server_info(Implementation::new(env!("CARGO_PKG_NAME"), VERSION))
    }
}
