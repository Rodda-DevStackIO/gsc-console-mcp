use std::{
    collections::BTreeMap,
    fmt,
    sync::{Arc, OnceLock},
    time::Duration,
};

use async_trait::async_trait;
use reqwest::Method;
use serde::Serialize;
use serde_json::{Map, Value};

use crate::auth::{Cache, Scope, ServiceAccount, TokenSource};

pub type Data = Map<String, Value>;
pub const SITES: &str = "https://www.googleapis.com/webmasters/v3/sites";
pub const SITEMAPS: &str = "https://www.googleapis.com/webmasters/v3/sites";

#[derive(Debug)]
pub enum Error {
    Auth(&'static str),
    Network,
    InvalidRequest,
    Api {
        method: Method,
        url: String,
        status: u16,
        body: String,
    },
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Auth(msg) => f.write_str(msg),
            Self::Network => {
                f.write_str("Google API request failed. Check network connectivity and try again.")
            }
            Self::InvalidRequest => f.write_str(
                "Invalid Google Search Console request. Check the endpoint and arguments.",
            ),
            Self::Api {
                method,
                url,
                status,
                body,
            } => write!(f, "{method} {url} → HTTP {status}: {body:.2000}"),
        }
    }
}
impl std::error::Error for Error {}

#[derive(Serialize)]
pub struct Request {
    #[serde(serialize_with = "serialize_method")]
    pub method: Method,
    pub url: String,
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    pub params: BTreeMap<String, String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub json: Option<Value>,
}

fn serialize_method<S: serde::Serializer>(method: &Method, s: S) -> Result<S::Ok, S::Error> {
    s.serialize_str(method.as_str())
}

impl Request {
    pub fn new(method: Method, url: impl Into<String>) -> Self {
        Self {
            method,
            url: url.into(),
            params: BTreeMap::new(),
            json: None,
        }
    }
}

#[derive(Debug, Serialize)]
pub struct SiteResult {
    pub endpoint: &'static str,
    pub data: Data,
}

pub struct Response {
    pub status: u16,
    pub body: String,
}

#[async_trait]
pub trait Transport: Send + Sync {
    async fn send(&self, request: reqwest::Request) -> Result<Response, Error>;
}

#[async_trait]
impl Transport for reqwest::Client {
    async fn send(&self, request: reqwest::Request) -> Result<Response, Error> {
        let response = self.execute(request).await.map_err(|_| Error::Network)?;
        let status = response.status().as_u16();
        let body = response.text().await.map_err(|_| Error::Network)?;
        Ok(Response { status, body })
    }
}

pub struct Client {
    source: Arc<dyn TokenSource>,
    transport: Option<Arc<dyn Transport>>,
    http: OnceLock<Result<reqwest::Client, ()>>,
    read: Cache,
    write: Cache,
}

impl Client {
    pub fn from_env() -> Self {
        Self {
            source: Arc::new(ServiceAccount::from_env()),
            transport: None,
            http: OnceLock::new(),
            read: Cache::default(),
            write: Cache::default(),
        }
    }

    pub fn new(source: Arc<dyn TokenSource>, transport: Arc<dyn Transport>) -> Self {
        Self {
            source,
            transport: Some(transport),
            http: OnceLock::new(),
            read: Cache::default(),
            write: Cache::default(),
        }
    }

    pub async fn list_sites(&self) -> Result<SiteResult, Error> {
        Ok(SiteResult {
            endpoint: "sites.list",
            data: self
                .execute(Scope::Read, &Request::new(Method::GET, SITES))
                .await?,
        })
    }

    pub async fn get_site(&self, site_url: &str) -> Result<SiteResult, Error> {
        let encoded = crate::validation::encode_segment(site_url);
        Ok(SiteResult {
            endpoint: "sites.get",
            data: self
                .execute(
                    Scope::Read,
                    &Request::new(Method::GET, format!("{SITES}/{encoded}")),
                )
                .await?,
        })
    }

    pub async fn add_site(&self, site_url: &str) -> Result<SiteResult, Error> {
        let encoded = crate::validation::encode_segment(site_url);
        Ok(SiteResult {
            endpoint: "sites.add",
            data: self
                .execute(
                    Scope::Write,
                    &Request::new(Method::PUT, format!("{SITES}/{encoded}")),
                )
                .await?,
        })
    }

    pub async fn delete_site(&self, site_url: &str) -> Result<SiteResult, Error> {
        let encoded = crate::validation::encode_segment(site_url);
        Ok(SiteResult {
            endpoint: "sites.delete",
            data: self
                .execute(
                    Scope::Write,
                    &Request::new(Method::DELETE, format!("{SITES}/{encoded}")),
                )
                .await?,
        })
    }

    pub async fn list_sitemaps(
        &self,
        site_url: &str,
        sitemap_index: Option<&str>,
    ) -> Result<SiteResult, Error> {
        let encoded = crate::validation::encode_segment(site_url);
        let mut req = Request::new(Method::GET, format!("{SITEMAPS}/{encoded}/sitemaps"));
        if let Some(idx) = sitemap_index {
            req.params.insert("sitemapIndex".into(), idx.into());
        }
        Ok(SiteResult {
            endpoint: "sitemaps.list",
            data: self.execute(Scope::Read, &req).await?,
        })
    }

    pub async fn get_sitemap(&self, site_url: &str, feedpath: &str) -> Result<SiteResult, Error> {
        let encoded_site = crate::validation::encode_segment(site_url);
        let encoded_feedpath = crate::validation::encode_segment(feedpath);
        Ok(SiteResult {
            endpoint: "sitemaps.get",
            data: self
                .execute(
                    Scope::Read,
                    &Request::new(
                        Method::GET,
                        format!("{SITEMAPS}/{encoded_site}/sitemaps/{encoded_feedpath}"),
                    ),
                )
                .await?,
        })
    }

    pub async fn submit_sitemap(
        &self,
        site_url: &str,
        feedpath: &str,
    ) -> Result<SiteResult, Error> {
        let encoded_site = crate::validation::encode_segment(site_url);
        let encoded_feedpath = crate::validation::encode_segment(feedpath);
        Ok(SiteResult {
            endpoint: "sitemaps.submit",
            data: self
                .execute(
                    Scope::Write,
                    &Request::new(
                        Method::PUT,
                        format!("{SITEMAPS}/{encoded_site}/sitemaps/{encoded_feedpath}"),
                    ),
                )
                .await?,
        })
    }

    pub async fn delete_sitemap(
        &self,
        site_url: &str,
        feedpath: &str,
    ) -> Result<SiteResult, Error> {
        let encoded_site = crate::validation::encode_segment(site_url);
        let encoded_feedpath = crate::validation::encode_segment(feedpath);
        Ok(SiteResult {
            endpoint: "sitemaps.delete",
            data: self
                .execute(
                    Scope::Write,
                    &Request::new(
                        Method::DELETE,
                        format!("{SITEMAPS}/{encoded_site}/sitemaps/{encoded_feedpath}"),
                    ),
                )
                .await?,
        })
    }

    pub async fn execute(&self, scope: Scope, req: &Request) -> Result<Data, Error> {
        let http = self
            .http
            .get_or_init(|| {
                reqwest::Client::builder()
                    .redirect(reqwest::redirect::Policy::none())
                    .retry(reqwest::retry::never())
                    .timeout(Duration::from_secs(60))
                    .build()
                    .map_err(|_| ())
            })
            .as_ref()
            .map_err(|_| Error::Network)?;
        let url = reqwest::Url::parse(&req.url).map_err(|_| Error::InvalidRequest)?;
        if url.scheme() != "https"
            || url.port().is_some()
            || !matches!(
                url.host_str(),
                Some("www.googleapis.com" | "searchconsole.googleapis.com")
            )
        {
            return Err(Error::InvalidRequest);
        }
        let mut builder = http.request(req.method.clone(), url);
        if !req.params.is_empty() {
            builder = builder.query(&req.params);
        }
        if let Some(body) = &req.json {
            builder = builder.json(body);
        }
        let cache = match scope {
            Scope::Read => &self.read,
            Scope::Write => &self.write,
        };
        let transport = self.transport.as_deref().unwrap_or(http);
        let mut rejected = None;
        let mut retries = 0;
        loop {
            let token = cache.get(self.source.as_ref(), scope).await?;
            let request = builder
                .try_clone()
                .ok_or(Error::InvalidRequest)?
                .bearer_auth(&token.value)
                .build()
                .map_err(|_| Error::InvalidRequest)?;
            let Response { status, mut body } = transport.send(request).await?;
            if status == 401 {
                cache.invalidate(&token).await;
                if rejected.is_none() {
                    rejected = Some(token);
                    continue;
                }
            }
            if (status == 429 || (500..600).contains(&status)) && retries < 3 {
                tokio::time::sleep(Duration::from_millis(500 << retries)).await;
                retries += 1;
                continue;
            }
            if (200..300).contains(&status) {
                if body.is_empty() {
                    return Ok(Data::new());
                }
                if let Ok(Value::Object(data)) = serde_json::from_str(&body) {
                    return Ok(data);
                }
            }
            for secret in rejected.iter().chain([&token]) {
                body = body.replace(&secret.value, "[redacted]");
            }
            return Err(Error::Api {
                method: req.method.clone(),
                url: req.url.clone(),
                status,
                body,
            });
        }
    }
}
