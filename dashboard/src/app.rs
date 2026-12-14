//! The HTTP application: API, sign-in gate, security headers and the pages.

use std::sync::Arc;

use axum::extract::{Query, Request, State};
use axum::http::{HeaderValue, StatusCode, header};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{any, get, post};
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::json;
use tower_http::compression::CompressionLayer;
use tower_http::set_header::SetResponseHeaderLayer;

use crate::assets;
use crate::catalog::CATALOG_JSON;
use crate::checks::{Checker, Env};
use crate::feed::{FEED_TIMEOUT, FeedService};
use crate::gate::{Gate, REALM};
use crate::me::{self, ME_TIMEOUT, MeService};
use crate::status::StatusService;

#[derive(Clone)]
pub struct AppState {
    pub status: Arc<StatusService>,
    pub feed: Arc<FeedService>,
    pub me: Arc<MeService>,
    pub gate: Option<Arc<Gate>>,
}

impl AppState {
    pub fn new(env: Env, checker: Checker) -> Self {
        let gate = Gate::from_env(&env).map(Arc::new);
        let feed = Arc::new(FeedService::from_env(&env, FEED_TIMEOUT, checker.uses_system_proxy()));
        let me = Arc::new(MeService::from_env(&env, ME_TIMEOUT, checker.uses_system_proxy()));
        Self { status: Arc::new(StatusService::new(checker, env)), feed, me, gate }
    }
}

const SECURITY_HEADERS: [(&str, &str); 7] = [
    ("x-content-type-options", "nosniff"),
    ("x-frame-options", "DENY"),
    ("referrer-policy", "strict-origin-when-cross-origin"),
    ("permissions-policy", "camera=(), microphone=(), geolocation=()"),
    ("strict-transport-security", "max-age=31536000; includeSubDomains"),
    ("cross-origin-opener-policy", "same-origin"),
    ("x-robots-tag", "noindex, nofollow"),
];

pub fn router(state: AppState) -> Router {
    let mut app = Router::new()
        .route("/api/health", get(health))
        .route("/api/status", get(status))
        .route("/api/platforms", get(platforms))
        .route("/api/feed", get(feed))
        .route("/api/me", get(me::me))
        .route("/api/me/logout", post(me::logout))
        .route("/enter", get(me::enter))
        .route("/api/{*rest}", any(api_not_found))
        .fallback(assets::serve)
        .layer(middleware::from_fn_with_state(state.clone(), require_sign_in));
    for (name, value) in SECURITY_HEADERS {
        app = app.layer(SetResponseHeaderLayer::if_not_present(
            header::HeaderName::from_static(name),
            HeaderValue::from_static(value),
        ));
    }
    app.layer(CompressionLayer::new()).with_state(state)
}

/// With the gate on, everything but the host's health check and the personal windows (their own session is
/// their key, `me.rs`) needs the username and password.
async fn require_sign_in(State(state): State<AppState>, request: Request, next: Next) -> Response {
    if let Some(gate) = &state.gate {
        let path = request.uri().path();
        let open = path == "/api/health" || me::is_personal(path);
        let authorization = request.headers().get(header::AUTHORIZATION).and_then(|v| v.to_str().ok());
        if !open && !gate.allows(authorization) {
            return (
                StatusCode::UNAUTHORIZED,
                [(header::WWW_AUTHENTICATE, REALM), (header::CACHE_CONTROL, "no-store")],
                "Sign in to EMJIEM Hub.",
            )
                .into_response();
        }
    }
    next.run(request).await
}

/// Always 200 (a slow or missing feed must never get the Hub restarted). `feed` is one word about the live feed —
/// ok, not-configured, refused … — so a deploy can be checked from outside without signing in; never data.
async fn health(State(state): State<AppState>) -> impl IntoResponse {
    (
        [(header::CACHE_CONTROL, "no-store")],
        Json(json!({
            "status": "ok",
            "service": "emjiem-hub",
            "version": env!("CARGO_PKG_VERSION"),
            "feed": state.feed.health_word(),
        })),
    )
}

#[derive(Deserialize)]
struct StatusQuery {
    fresh: Option<String>,
}

async fn status(State(state): State<AppState>, Query(query): Query<StatusQuery>) -> impl IntoResponse {
    let payload = state.status.get(query.fresh.as_deref() == Some("1")).await;
    ([(header::CACHE_CONTROL, "no-store")], Json(payload))
}

async fn feed(State(state): State<AppState>) -> impl IntoResponse {
    let payload = state.feed.get().await;
    ([(header::CACHE_CONTROL, "no-store")], Json(payload))
}

async fn platforms() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "application/json; charset=utf-8"), (header::CACHE_CONTROL, "private, max-age=300")],
        CATALOG_JSON,
    )
}

async fn api_not_found() -> impl IntoResponse {
    (StatusCode::NOT_FOUND, [(header::CACHE_CONTROL, "no-store")], Json(json!({ "error": "not found" })))
}
