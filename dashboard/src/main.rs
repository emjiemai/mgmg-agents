use std::net::{IpAddr, Ipv4Addr, SocketAddr};
use std::process::ExitCode;

use emjiem_hub::checks::{Checker, Env};
use emjiem_hub::gate::{GateConfig, gate_config};
use emjiem_hub::{AppState, assets, router};

#[tokio::main]
async fn main() -> ExitCode {
    let env: Env = std::env::vars().collect();

    if gate_config(&env) == GateConfig::Incomplete {
        eprintln!("HUB_USERNAME and HUB_PASSWORD must both be set (or neither). Refusing to start unprotected.");
        return ExitCode::FAILURE;
    }
    if !assets::embedded() {
        eprintln!(
            "warning: web/out was not built before this binary; only the API is served. Run `npm run build` in web/ first."
        );
    }

    let port: u16 = env.get("PORT").and_then(|p| p.parse().ok()).unwrap_or(3000);
    let host: IpAddr = env.get("HOST").and_then(|h| h.parse().ok()).unwrap_or(IpAddr::V4(Ipv4Addr::UNSPECIFIED));
    let address = SocketAddr::new(host, port);
    let gate_on = gate_config(&env) == GateConfig::On;
    let feed_on = emjiem_hub::feed::feed_target(&env).is_some();
    let state = AppState::new(env, Checker::default());
    tokio::spawn(state.feed.clone().warm_up(emjiem_hub::feed::FEED_TTL));
    let app = router(state);

    let listener = match tokio::net::TcpListener::bind(address).await {
        Ok(listener) => listener,
        Err(error) => {
            eprintln!("cannot listen on {address}: {error}");
            return ExitCode::FAILURE;
        }
    };
    println!(
        "EMJIEM Hub on http://{address} (sign-in {}, live feed {})",
        if gate_on { "on" } else { "off" },
        if feed_on { "on" } else { "off" }
    );

    if let Err(error) = axum::serve(listener, app).with_graceful_shutdown(shutdown()).await {
        eprintln!("server error: {error}");
        return ExitCode::FAILURE;
    }
    ExitCode::SUCCESS
}

/// Stop accepting connections on Ctrl-C or SIGTERM (how hosts stop a service), then finish open requests.
async fn shutdown() {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    #[cfg(unix)]
    let terminate = async {
        if let Ok(mut signal) = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            signal.recv().await;
        }
    };
    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();
    tokio::select! {
        () = ctrl_c => {},
        () = terminate => {},
    }
}
