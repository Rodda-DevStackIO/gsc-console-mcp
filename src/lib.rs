pub mod analytics;
pub mod auth;
pub mod client;
pub mod inspection;
mod schemas;
mod server;
pub mod validation;

pub use server::{Diagnostics, Server};

/// Long-running operations await progress inline and can be interrupted during delivery.
#[async_trait::async_trait]
pub trait Progress: Sync {
    async fn cancelled(&self);
    async fn report(&self, done: usize, total: usize);
}
