use crate::{analytics, inspection};
use rmcp::model::JsonObject;
use serde_json::{Value, json};
use std::sync::Arc;

pub fn schema(value: Value) -> Arc<JsonObject> {
    Arc::new(value.as_object().expect("static schema object").clone())
}

pub fn data_result(title: &str) -> Arc<JsonObject> {
    schema(json!({
        "type":"object","title":title,
        "properties":{"endpoint":{"type":"string"},"data":{"type":"object","additionalProperties":true}},
        "required":["endpoint","data"]
    }))
}

pub fn analytics_input(all: bool) -> Arc<JsonObject> {
    let mut props = json!({
        "site_url":{"type":"string"},"start_date":{"type":"string"},"end_date":{"type":"string"},
        "dimensions":{"anyOf":[{"type":"array","items":{"type":"string"}},{"type":"null"}],"default":null},
        "search_type":{"type":"string","default":"web"},
        "filters":{"anyOf":[{"type":"array","items":{"$ref":"#/$defs/Filter"}},{"type":"null"}],"default":null}
    });
    if all {
        props["max_rows"] = json!({"type":"integer","default":analytics::MAX_ROWS});
        props["timeout_s"] = json!({"type":"number","default":analytics::TIMEOUT});
    } else {
        for name in ["aggregation_type", "data_state"] {
            props[name] = json!({"anyOf":[{"type":"string"},{"type":"null"}],"default":null});
        }
        props["row_limit"] = json!({"type":"integer","default":analytics::PAGE_SIZE});
        props["start_row"] = json!({"type":"integer","default":0});
    }
    schema(json!({
        "type":"object","properties":props,"required":["site_url","start_date","end_date"],
        "$defs":{"Filter":{
            "title":"Filter","description":"One dimension filter — the searchAnalytics filter shape.",
            "type":"object","required":["dimension","operator","expression"],
            "properties":{
                "dimension":{"type":"string"},
                "operator":{"type":"string","enum":analytics::OPERATORS},
                "expression":{"type":"string"}
            }
        }}
    }))
}

pub fn export_result() -> Arc<JsonObject> {
    schema(json!({
        "type":"object","title":"AnalyticsAllResult",
        "properties":{
            "endpoint":{"type":"string"},
            "rows":{"type":"array","items":{"type":"object","additionalProperties":true}},
            "truncated":{"type":"boolean"},"pages_fetched":{"type":"integer"}
        },
        "required":["endpoint","rows","truncated","pages_fetched"]
    }))
}

pub fn single_input() -> Arc<JsonObject> {
    schema(json!({
        "type":"object","required":["site_url","inspection_url"],
        "properties":{"site_url":{"type":"string"},"inspection_url":{"type":"string"},
                      "language_code":{"type":"string","default":"en-US"}}
    }))
}

pub fn batch_input() -> Arc<JsonObject> {
    schema(json!({
        "type":"object","required":["site_url","urls"],
        "properties":{
            "site_url":{"type":"string"},"urls":{"type":"array","items":{"type":"string"}},
            "max_urls":{"type":"integer","default":inspection::MAX_URLS},
            "concurrency":{"type":"integer","default":inspection::CONCURRENCY}
        }
    }))
}

pub fn site_input() -> Arc<JsonObject> {
    schema(json!({
        "type":"object","required":["site_url"],
        "properties":{"site_url":{"type":"string"}}
    }))
}

pub fn sitemap_input() -> Arc<JsonObject> {
    schema(json!({
        "type":"object","required":["site_url","feedpath"],
        "properties":{"site_url":{"type":"string"},"feedpath":{"type":"string"}}
    }))
}

pub fn sitemap_index_input() -> Arc<JsonObject> {
    schema(json!({
        "type":"object","required":["site_url"],
        "properties":{"site_url":{"type":"string"},"sitemap_index":{"type":"string","default":null}}
    }))
}

pub fn site_write_input() -> Arc<JsonObject> {
    schema(json!({
        "type":"object","required":["site_url"],
        "properties":{
            "site_url":{"type":"string"},
            "dry_run":{"type":"boolean","default":false},
            "confirm":{"type":"boolean","default":false}
        }
    }))
}

pub fn sitemap_write_input() -> Arc<JsonObject> {
    schema(json!({
        "type":"object","required":["site_url","feedpath"],
        "properties":{
            "site_url":{"type":"string"},
            "feedpath":{"type":"string"},
            "dry_run":{"type":"boolean","default":false},
            "confirm":{"type":"boolean","default":false}
        }
    }))
}

pub fn batch_result() -> Arc<JsonObject> {
    schema(json!({
        "type":"object","title":"InspectBatchResult",
        "properties":{
            "endpoint":{"type":"string"},
            "results":{"type":"array","items":{"type":"object","additionalProperties":true}},
            "count":{"type":"integer"},"truncated":{"type":"boolean"}
        },
        "required":["endpoint","results","count","truncated"]
    }))
}
