use std::{env, sync::Arc};

use crate::client::Client;
use rmcp::{
    RoleServer, ServerHandler,
    handler::server::router::tool::ToolRouter,
    model::{CallToolResult, Implementation, JsonObject, ServerCapabilities, ServerConfig},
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

fn schema(value: Value) -> Arc<JsonObject> {
    Arc::new(value.as_object().expect("static schema object").clone())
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
        output_schema = schema(json!({
            "type": "object", "title": "SiteResult",
            "properties": {
                "endpoint": {"type": "string"},
                "data": {"type": "object", "additionalProperties": true}
            },
            "required": ["endpoint", "data"]
        }))
    )]
    async fn list_sites(&self, context: RequestContext<RoleServer>) -> CallToolResult {
        tokio::select! {
            biased;
            _=context.ct.cancelled()=>CallToolResult::error(vec![rmcp::model::ContentBlock::text("Request cancelled")]),
            result=self.client.list_sites()=>match result {
                Ok(result)=>CallToolResult::structured(json!(result)),
                Err(error)=>CallToolResult::error(vec![rmcp::model::ContentBlock::text(error.to_string())]),
            }
        }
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
            "endpoints": ["sites.list"]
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
