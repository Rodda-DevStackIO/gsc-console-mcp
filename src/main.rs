use gsc_console_mcp::{Diagnostics, Server};
use rmcp::{ServiceExt, transport::stdio};

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let service = Server::new(Diagnostics::from_env()).serve(stdio()).await?;
    service.waiting().await?;
    Ok(())
}
