use std::{
    env,
    io::ErrorKind,
    path::PathBuf,
    sync::Arc,
    time::{Duration, SystemTime},
};

use async_trait::async_trait;
use tokio::{
    sync::Mutex,
    time::{Instant, timeout},
};
use yup_oauth2::{ServiceAccountAuthenticator, parse_service_account_key};

use crate::client::Error;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Scope {
    Read,
    Write,
}

impl Scope {
    pub fn url(self) -> &'static str {
        match self {
            Self::Read => "https://www.googleapis.com/auth/webmasters.readonly",
            Self::Write => "https://www.googleapis.com/auth/webmasters",
        }
    }
}

pub struct Token {
    pub(crate) value: String,
    expires: Instant,
}

impl Token {
    pub fn new(value: String, lifetime: Duration) -> Self {
        Self {
            value,
            expires: Instant::now() + lifetime,
        }
    }
}

#[async_trait]
pub trait TokenSource: Send + Sync {
    async fn mint(&self, scope: Scope) -> Result<Token, Error>;
}

pub struct ServiceAccount(Option<PathBuf>);

impl ServiceAccount {
    pub fn from_env() -> Self {
        Self::new(env::var_os("GSC_CREDENTIALS_PATH").map(PathBuf::from))
    }
    pub fn new(path: Option<PathBuf>) -> Self {
        Self(path.filter(|p| !p.as_os_str().is_empty()))
    }
}

const INVALID: &str = "Cannot parse service-account key. Set GSC_CREDENTIALS_PATH to a valid Google service-account JSON key file.";
const REFRESH: &str = "Cannot refresh Google access token. Check GSC_CREDENTIALS_PATH, system clock and network connectivity.";

const WRITE_FLAG_ENV: &str = "GSC_ALLOW_WRITE";
const DESTRUCTIVE_FLAG_ENV: &str = "GSC_ALLOW_DESTRUCTIVE";

pub fn require_write(destructive: bool) -> Result<(), String> {
    if !env::var(WRITE_FLAG_ENV).is_ok_and(|v| v == "1" || v.eq_ignore_ascii_case("true")) {
        return Err(format!(
            "Refusing to run: set {WRITE_FLAG_ENV}=true to enable write tools."
        ));
    }
    if destructive
        && !env::var(DESTRUCTIVE_FLAG_ENV).is_ok_and(|v| v == "1" || v.eq_ignore_ascii_case("true"))
    {
        return Err(format!(
            "Refusing to run: destructive operation requires {DESTRUCTIVE_FLAG_ENV}=true (dry-run previews included)."
        ));
    }
    Ok(())
}

pub fn require_confirm(confirm: bool, action: &str, target: &str) -> Result<(), String> {
    if !confirm {
        return Err(format!(
            "Refusing to execute: {action} on {target} is a WRITE/DESTRUCTIVE action. Ask the user for explicit permission first, then call again with confirm=true only after they approve. (Use dry_run=true to preview the exact request without acting.)"
        ));
    }
    Ok(())
}

#[async_trait]
impl TokenSource for ServiceAccount {
    async fn mint(&self, scope: Scope) -> Result<Token, Error> {
        let path = self.0.as_ref().ok_or(Error::Auth(
            "No credentials path. Set GSC_CREDENTIALS_PATH to your service-account JSON key file.",
        ))?;
        let bytes = tokio::fs::read(path).await.map_err(|e| {
            Error::Auth(match e.kind() {
                ErrorKind::NotFound => "Credentials file not found. Check GSC_CREDENTIALS_PATH.",
                _ => "Cannot read service-account key. Set GSC_CREDENTIALS_PATH to a readable JSON file.",
            })
        })?;
        let key = parse_service_account_key(bytes).map_err(|_| Error::Auth(INVALID))?;
        if key.key_type.as_deref() != Some("service_account")
            || key.client_email.trim().is_empty()
            || key.token_uri != "https://oauth2.googleapis.com/token"
        {
            return Err(Error::Auth(INVALID));
        }
        // A fresh authenticator per mint keeps the scoped cache below authoritative.
        // Building the TLS connector loads native certificate stores synchronously.
        let auth = tokio::task::spawn_blocking(move || {
            tokio::runtime::Handle::current()
                .block_on(ServiceAccountAuthenticator::builder(key).build())
        })
        .await
        .map_err(|_| Error::Auth(REFRESH))?
        .map_err(|_| Error::Auth(INVALID))?;
        let token = timeout(Duration::from_secs(60), auth.token(&[scope.url()]))
            .await
            .map_err(|_| Error::Auth(REFRESH))?
            .map_err(|_| Error::Auth(REFRESH))?;
        let lifetime = SystemTime::from(token.expiration_time().ok_or(Error::Auth(REFRESH))?)
            .duration_since(SystemTime::now())
            .map_err(|_| Error::Auth(REFRESH))?;
        let value = token
            .token()
            .filter(|v| !v.is_empty())
            .ok_or(Error::Auth(REFRESH))?;
        Ok(Token::new(value.into(), lifetime))
    }
}

#[derive(Default)]
pub(crate) struct Cache(Mutex<Option<Arc<Token>>>);

impl Cache {
    pub async fn invalidate(&self, rejected: &Arc<Token>) {
        let mut slot = self.0.lock().await;
        // A delayed 401 must not evict another request's fresh token.
        if slot
            .as_ref()
            .is_some_and(|token| Arc::ptr_eq(token, rejected))
        {
            *slot = None;
        }
    }

    pub async fn get(&self, source: &dyn TokenSource, scope: Scope) -> Result<Arc<Token>, Error> {
        // Lock only this scope, never the API call. Dropping a waiter or mint
        // future on cancellation cannot leave a detached cache updater.
        let mut slot = self.0.lock().await;
        if let Some(token) = slot.as_ref()
            && token.expires > Instant::now() + Duration::from_secs(60)
        {
            return Ok(token.clone());
        }
        *slot = None;
        let token = Arc::new(source.mint(scope).await?);
        *slot = Some(token.clone());
        Ok(token)
    }
}
