//! The server end to end, in process: a mock of the checked services runs on a local port, and
//! requests go through the full router (gate, headers, compression, API, pages).

use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;

use axum::Router;
use axum::body::Body;
use axum::http::{HeaderMap, Request, StatusCode, header};
use axum::routing::{get, post};
use base64::Engine as _;
use emjiem_hub::assets::Pages;
use emjiem_hub::checks::{Checker, Env};
use emjiem_hub::{AppState, router};
use http_body_util::BodyExt;
use serde_json::{Value, json};
use tower::ServiceExt;

struct Upstream {
    base: String,
    omai_hits: Arc<AtomicUsize>,
    feed_hits: Arc<AtomicUsize>,
}

async fn upstream() -> Upstream {
    let omai_hits = Arc::new(AtomicUsize::new(0));
    let hits = omai_hits.clone();
    let feed_hits = Arc::new(AtomicUsize::new(0));
    let fed = feed_hits.clone();
    let app = Router::new()
        .route(
            "/mgmg/hub/feed",
            get(move |headers: HeaderMap| {
                let fed = fed.clone();
                async move {
                    fed.fetch_add(1, Ordering::SeqCst);
                    let key = headers.get(header::AUTHORIZATION).and_then(|v| v.to_str().ok());
                    if key == Some("Bearer k1") {
                        (StatusCode::OK, axum::Json(json!({"version": 1, "today": "2026-12-12", "days": []})))
                    } else {
                        (StatusCode::UNAUTHORIZED, axum::Json(json!({"detail": "unauthorized"})))
                    }
                }
            }),
        )
        .route("/old/hub/feed", get(|| async { axum::Json(json!({"version": 99})) }))
        .route("/part/hub/feed", get(|| async { axum::Json(json!({"version": 1, "problems": ["errors"]})) }))
        .route(
            "/mgmg/hub/session",
            post(|headers: HeaderMap, axum::Json(body): axum::Json<Value>| async move {
                if headers.get(header::AUTHORIZATION).and_then(|v| v.to_str().ok()) != Some("Bearer k1") {
                    return (StatusCode::UNAUTHORIZED, axum::Json(json!({"detail": "unauthorized"})));
                }
                match body["token"].as_str() {
                    Some("good") => (StatusCode::OK, axum::Json(json!({"session": "sess1", "hours": 12, "lang": "ru"}))),
                    Some("gone") => (StatusCode::FORBIDDEN, axum::Json(json!({"detail": "not active"}))),
                    _ => (StatusCode::UNAUTHORIZED, axum::Json(json!({"detail": "expired"}))),
                }
            }),
        )
        .route(
            "/mgmg/hub/me",
            get(|headers: HeaderMap, axum::extract::Query(q): axum::extract::Query<std::collections::HashMap<String, String>>| async move {
                if headers.get(header::AUTHORIZATION).and_then(|v| v.to_str().ok()) != Some("Bearer k1") {
                    return (StatusCode::UNAUTHORIZED, axum::Json(json!({"detail": "unauthorized"})));
                }
                match headers.get("x-hub-session").and_then(|v| v.to_str().ok()) {
                    Some("sess1") => (StatusCode::OK, axum::Json(json!({"version": 1, "windows": ["self"], "days": q.get("days"), "lang": q.get("lang"), "day": q.get("day")}))),
                    Some("gone") => (StatusCode::FORBIDDEN, axum::Json(json!({"detail": "not active"}))),
                    _ => (StatusCode::UNAUTHORIZED, axum::Json(json!({"detail": "expired"}))),
                }
            }),
        )
        .route("/mgmg/health", get(|| async { axum::Json(json!({"status": "ok", "database": true})) }))
        .route(
            "/omai/health",
            get(move || {
                let hits = hits.clone();
                async move {
                    hits.fetch_add(1, Ordering::SeqCst);
                    axum::Json(json!({"ok": true, "sources": [
                        {"source": "sap", "age_minutes": 18000, "stale": true},
                        {"source": "1c", "age_minutes": 7, "stale": false},
                        {"source": "billz", "age_minutes": null}
                    ]}))
                }
            }),
        )
        .route(
            "/slow/health",
            get(|| async {
                tokio::time::sleep(Duration::from_secs(3)).await;
                "late"
            }),
        );
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    Upstream { base: format!("http://{address}"), omai_hits, feed_hits }
}

fn env(pairs: &[(&str, &str)]) -> Env {
    pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect()
}

fn app(env: Env) -> Router {
    router(AppState::new(env, Checker::new(Duration::from_millis(400), false)))
}

async fn call(app: &Router, request: Request<Body>) -> (StatusCode, HeaderMap, Vec<u8>) {
    let response = app.clone().oneshot(request).await.unwrap();
    let status = response.status();
    let headers = response.headers().clone();
    let body = response.into_body().collect().await.unwrap().to_bytes().to_vec();
    (status, headers, body)
}

fn get_req(path: &str) -> Request<Body> {
    Request::get(path).body(Body::empty()).unwrap()
}

#[tokio::test]
async fn status_reads_services_once_and_caches() {
    let up = upstream().await;
    let app = app(env(&[
        ("MGMG_API_URL", &format!("{}/mgmg", up.base)),
        ("OMAI_API_URL", &format!("{}/omai", up.base)),
        ("AIPRO_API_URL", &format!("{}/slow", up.base)),
        ("OPS_BOT_USERNAME", "@OpsBot_1"),
        ("HUB_PUBLIC_STATUS", "off"),
    ]));

    let (status, headers, body) = call(&app, get_req("/api/status")).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(headers[header::CACHE_CONTROL], "no-store");
    let payload: Value = serde_json::from_slice(&body).unwrap();
    let results = &payload["results"];
    assert_eq!(results["mgmg"]["state"], "up");
    assert_eq!(results["sap"]["state"], "degraded");
    assert_eq!(results["sap"]["detail"], "stale");
    assert_eq!(results["onec"]["state"], "up");
    assert_eq!(results["billz"]["detail"], "never synced");
    assert_eq!(results["aipro"]["state"], "down");
    assert_eq!(results["aipro"]["detail"], "timeout");
    assert!(results.get("render").is_none(), "status pages are off");
    // omai, sap, 1C and Billz all read OMAI's /health: one request.
    assert_eq!(up.omai_hits.load(Ordering::SeqCst), 1);
    assert!(payload["links"]["ops-bot"].as_array().unwrap().iter().any(|l| l["href"] == "https://t.me/OpsBot_1"));
    let connectors = payload["connectors"].as_array().unwrap();
    assert!(connectors.iter().any(|c| c["id"] == "OMAI_API_URL" && c["configured"] == true));
    // connector settings are reported by name only (links, by design, carry public addresses)
    assert!(!serde_json::to_string(connectors).unwrap().contains(&up.base));

    // cached, and "check now" within 5 s reuses the same answer
    call(&app, get_req("/api/status")).await;
    call(&app, get_req("/api/status?fresh=1")).await;
    assert_eq!(up.omai_hits.load(Ordering::SeqCst), 1);
}

#[tokio::test]
async fn api_basics() {
    let app = app(Env::new());
    let (status, _, body) = call(&app, get_req("/api/health")).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(serde_json::from_slice::<Value>(&body).unwrap()["status"], "ok");

    let (status, headers, body) = call(&app, get_req("/api/platforms")).await;
    assert_eq!(status, StatusCode::OK);
    assert!(headers[header::CONTENT_TYPE].to_str().unwrap().starts_with("application/json"));
    assert!(serde_json::from_slice::<Value>(&body).unwrap()["platforms"].as_array().unwrap().len() >= 30);

    let (status, _, _) = call(&app, get_req("/api/nope")).await;
    assert_eq!(status, StatusCode::NOT_FOUND);

    let (status, headers, _) = call(&app, Request::post("/en").body(Body::empty()).unwrap()).await;
    assert_eq!(status, StatusCode::METHOD_NOT_ALLOWED);
    assert_eq!(headers[header::ALLOW], "GET, HEAD");
}

#[tokio::test]
async fn security_headers_on_every_answer() {
    let app = app(Env::new());
    for path in ["/api/health", "/nope", "/"] {
        let (_, headers, _) = call(&app, get_req(path)).await;
        assert_eq!(headers["x-frame-options"], "DENY", "{path}");
        assert_eq!(headers["x-content-type-options"], "nosniff", "{path}");
        assert_eq!(headers["x-robots-tag"], "noindex, nofollow", "{path}");
    }
}

#[tokio::test]
async fn sign_in_gate() {
    let app = app(env(&[("HUB_USERNAME", "boss"), ("HUB_PASSWORD", "s3cret")]));
    let (status, headers, _) = call(&app, get_req("/en/platforms")).await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    assert!(headers[header::WWW_AUTHENTICATE].to_str().unwrap().starts_with("Basic realm="));
    assert_eq!(call(&app, get_req("/api/status")).await.0, StatusCode::UNAUTHORIZED);
    assert_eq!(call(&app, get_req("/api/platforms")).await.0, StatusCode::UNAUTHORIZED);
    assert_eq!(call(&app, get_req("/api/health")).await.0, StatusCode::OK, "the host's health check stays open");

    let credentials = base64::engine::general_purpose::STANDARD.encode("boss:s3cret");
    let signed_in = Request::get("/api/platforms")
        .header(header::AUTHORIZATION, format!("Basic {credentials}"))
        .body(Body::empty())
        .unwrap();
    assert_eq!(call(&app, signed_in).await.0, StatusCode::OK);
}

#[tokio::test]
async fn redirects_to_the_visitors_language() {
    let app = app(Env::new());
    let (status, headers, _) = call(&app, get_req("/")).await;
    assert_eq!((status, headers[header::LOCATION].to_str().unwrap()), (StatusCode::FOUND, "/uz"));

    let saved = Request::get("/").header(header::COOKIE, "hub_lang=ru").body(Body::empty()).unwrap();
    assert_eq!(call(&app, saved).await.1[header::LOCATION], "/ru");

    let (_, headers, _) = call(&app, get_req("/platforms?filter=attention")).await;
    assert_eq!(
        headers[header::LOCATION],
        "/uz/platforms?filter=attention",
        "addresses from the first version keep working"
    );

    let (_, headers, _) = call(&app, get_req("/en/map/")).await;
    assert_eq!(headers[header::LOCATION], "/en/map");

    assert_eq!(call(&app, get_req("/../Cargo.toml")).await.0, StatusCode::NOT_FOUND);
    assert_eq!(call(&app, get_req("/%2e%2e/Cargo.toml")).await.0, StatusCode::NOT_FOUND);
}

/// These need the built pages (web/out); CI builds them before `cargo test`.
#[tokio::test]
async fn serves_the_pages() {
    if !emjiem_hub::assets::embedded() {
        eprintln!("web/out not built: skipping page checks");
        return;
    }
    let app = app(Env::new());

    let request = Request::get("/en/platforms").header(header::COOKIE, "hub_theme=dark").body(Body::empty()).unwrap();
    let (status, headers, body) = call(&app, request).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(headers[header::CONTENT_TYPE], "text/html; charset=utf-8");
    assert_eq!(headers[header::CACHE_CONTROL], "no-cache");
    let html = String::from_utf8(body).unwrap();
    assert!(html.contains(r#"<html lang="en" data-theme="dark""#), "language and appearance set on the server");

    let (status, _, body) = call(&app, get_req("/ru")).await;
    assert_eq!(status, StatusCode::OK);
    assert!(String::from_utf8(body).unwrap().contains(r#"<html lang="ru""#));

    // hashed assets: cached for good, with an ETag
    let asset =
        Pages::iter().find(|name| name.starts_with("_next/static/") && name.ends_with(".js")).expect("a script");
    let (status, headers, _) = call(&app, get_req(&format!("/{asset}"))).await;
    assert_eq!(status, StatusCode::OK);
    assert!(headers[header::CACHE_CONTROL].to_str().unwrap().contains("immutable"));
    let tag = headers[header::ETAG].clone();
    let again = Request::get(format!("/{asset}")).header(header::IF_NONE_MATCH, tag).body(Body::empty()).unwrap();
    assert_eq!(call(&app, again).await.0, StatusCode::NOT_MODIFIED);

    // navigation payloads have "$" in their names; browsers send it percent-encoded
    if let Some(payload) = Pages::iter().find(|name| name.contains('$')) {
        let encoded = payload.replace('$', "%24");
        assert_eq!(call(&app, get_req(&format!("/{encoded}"))).await.0, StatusCode::OK, "{payload}");
    }

    let (status, headers, _) = call(&app, get_req("/en/nope")).await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    assert_eq!(headers[header::CONTENT_TYPE], "text/html; charset=utf-8");

    let compressed = Request::get("/en").header(header::ACCEPT_ENCODING, "br").body(Body::empty()).unwrap();
    assert_eq!(call(&app, compressed).await.1[header::CONTENT_ENCODING], "br");
}

#[tokio::test]
async fn feed_is_read_with_the_key_and_cached() {
    let up = upstream().await;
    let app = app(env(&[("MGMG_API_URL", &format!("{}/mgmg", up.base)), ("HUB_FEED_SECRET", "k1")]));
    let (status, headers, body) = call(&app, get_req("/api/feed")).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(headers[header::CACHE_CONTROL], "no-store");
    let payload: Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(payload["available"], true);
    assert_eq!(payload["stale"], false);
    assert_eq!(payload["feed"]["today"], "2026-12-12");
    assert!(payload["fetchedAt"].as_str().unwrap().ends_with('Z'));
    // the key never comes back to the browser
    assert!(!String::from_utf8_lossy(&body).contains("k1"));
    // one fetch a minute whoever asks
    call(&app, get_req("/api/feed")).await;
    assert_eq!(up.feed_hits.load(Ordering::SeqCst), 1);
}

#[tokio::test]
async fn the_open_health_check_says_how_the_feed_is_without_data() {
    let up = upstream().await;
    let state = AppState::new(
        env(&[
            ("MGMG_API_URL", &format!("{}/mgmg", up.base)),
            ("HUB_FEED_SECRET", "k1"),
            ("HUB_USERNAME", "u"),
            ("HUB_PASSWORD", "p"),
        ]),
        Checker::new(Duration::from_millis(400), false),
    );
    let gated = router(state.clone());
    let word = |body: Vec<u8>| serde_json::from_slice::<Value>(&body).unwrap()["feed"].clone();
    let (status, _, body) = call(&gated, get_req("/api/health")).await;
    assert_eq!((status, word(body)), (StatusCode::OK, json!("not-checked")), "open, and asking never fetches");
    assert_eq!(up.feed_hits.load(Ordering::SeqCst), 0);
    // the start-up fetch: one answer, then it stops
    state.feed.clone().warm_up(Duration::from_millis(10)).await;
    assert_eq!(up.feed_hits.load(Ordering::SeqCst), 1);
    let (_, _, body) = call(&gated, get_req("/api/health")).await;
    assert!(!String::from_utf8_lossy(&body).contains("2026-12-12"), "no feed data on the open path");
    assert_eq!(word(body), json!("ok"));

    let refused = AppState::new(
        env(&[("MGMG_API_URL", &format!("{}/mgmg", up.base)), ("HUB_FEED_SECRET", "nope")]),
        Checker::new(Duration::from_millis(400), false),
    );
    refused.feed.get().await;
    assert_eq!(word(call(&router(refused), get_req("/api/health")).await.2), json!("refused"));

    // answered, but a section failed on mgmg-api: "partial", and the start-up fetch stops (it did answer)
    let part = AppState::new(
        env(&[("MGMG_API_URL", &format!("{}/part", up.base)), ("HUB_FEED_SECRET", "k1")]),
        Checker::new(Duration::from_millis(400), false),
    );
    part.feed.clone().warm_up(Duration::from_millis(10)).await;
    assert_eq!(word(call(&router(part), get_req("/api/health")).await.2), json!("partial"));
    assert_eq!(word(call(&app(Env::new()), get_req("/api/health")).await.2), json!("not-configured"));
}

#[tokio::test]
async fn feed_failures_are_named_never_raised() {
    let up = upstream().await;
    let wrong = app(env(&[("MGMG_API_URL", &format!("{}/mgmg", up.base)), ("HUB_FEED_SECRET", "nope")]));
    let (status, _, body) = call(&wrong, get_req("/api/feed")).await;
    assert_eq!(status, StatusCode::OK);
    let payload: Value = serde_json::from_slice(&body).unwrap();
    assert_eq!((payload["available"].clone(), payload["reason"].clone()), (json!(false), json!("refused")));

    let missing = app(env(&[("MGMG_API_URL", &format!("{}/none", up.base)), ("HUB_FEED_SECRET", "k1")]));
    let payload: Value = serde_json::from_slice(&call(&missing, get_req("/api/feed")).await.2).unwrap();
    assert_eq!(payload["reason"], "not-enabled");

    let newer = app(env(&[("MGMG_API_URL", &format!("{}/old", up.base)), ("HUB_FEED_SECRET", "k1")]));
    let payload: Value = serde_json::from_slice(&call(&newer, get_req("/api/feed")).await.2).unwrap();
    assert_eq!(payload["reason"], "bad-answer");

    let off = app(env(&[("MGMG_API_URL", &format!("{}/mgmg", up.base))]));
    let payload: Value = serde_json::from_slice(&call(&off, get_req("/api/feed")).await.2).unwrap();
    assert_eq!(payload["reason"], "not-configured");
}

#[tokio::test]
async fn feed_sits_behind_the_gate() {
    let app = app(env(&[("HUB_USERNAME", "u"), ("HUB_PASSWORD", "p")]));
    let (status, _, _) = call(&app, get_req("/api/feed")).await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
}

fn with_cookie(path: &str, cookie: &str) -> Request<Body> {
    Request::get(path).header(header::COOKIE, cookie).body(Body::empty()).unwrap()
}

#[tokio::test]
async fn a_bot_link_opens_the_persons_own_window_once() {
    let up = upstream().await;
    let mgmg = format!("{}/mgmg", up.base);
    let app =
        app(env(&[("MGMG_API_URL", &mgmg), ("HUB_FEED_SECRET", "k1"), ("HUB_USERNAME", "it"), ("HUB_PASSWORD", "pw")]));

    // the link: a session cookie (HttpOnly, Secure) and the page in the person's own language — no IT password
    let (status, headers, _) = call(&app, get_req("/enter?t=good")).await;
    assert_eq!(status, StatusCode::SEE_OTHER);
    assert_eq!(headers[header::LOCATION], "/ru/me");
    assert_eq!(headers[header::REFERRER_POLICY], "no-referrer");
    assert_eq!(headers[header::CACHE_CONTROL], "no-store");
    let cookie = headers[header::SET_COOKIE].to_str().unwrap();
    assert!(
        cookie.starts_with("hub_me=sess1;") && cookie.contains("HttpOnly") && cookie.contains("Secure"),
        "{cookie}"
    );

    // a used, forged or missing link: the page says so, no cookie
    for (path, note) in [
        ("/enter?t=used", "expired"),
        ("/enter", "expired"),
        ("/enter?t=a%20b", "expired"),
        ("/enter?t=gone", "inactive"),
    ] {
        let (status, headers, _) = call(&app, get_req(path)).await;
        assert_eq!(status, StatusCode::SEE_OTHER, "{path}");
        assert_eq!(headers[header::LOCATION], format!("/uz/me?e={note}").as_str(), "{path}");
        assert!(headers.get(header::SET_COOKIE).is_none(), "{path}");
    }

    // the window: read with the session; days and language checked before they are sent on
    let (status, headers, body) = call(&app, with_cookie("/api/me?days=7&lang=en", "hub_me=sess1")).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(headers[header::CACHE_CONTROL], "no-store");
    let window: Value = serde_json::from_slice(&body).unwrap();
    assert_eq!((window["days"].as_str(), window["lang"].as_str()), (Some("7"), Some("en")));
    let (_, _, body) = call(&app, with_cookie("/api/me?days=999&lang=fr", "hub_me=sess1")).await;
    let window: Value = serde_json::from_slice(&body).unwrap();
    assert_eq!((window["days"].as_str(), window.get("lang").and_then(Value::as_str)), (Some("30"), None));
    // the work process's day: a plain date goes on, anything else is dropped
    let (_, _, body) = call(&app, with_cookie("/api/me?day=2026-12-14", "hub_me=sess1")).await;
    assert_eq!(serde_json::from_slice::<Value>(&body).unwrap()["day"].as_str(), Some("2026-12-14"));
    for bad in ["2026-12-1", "2026_12_14", "2026-12-14x", "../../x", "2026-1a-14"] {
        let (_, _, body) = call(&app, with_cookie(&format!("/api/me?day={bad}"), "hub_me=sess1")).await;
        assert!(serde_json::from_slice::<Value>(&body).unwrap()["day"].is_null(), "{bad}");
    }

    // no session, an expired one, a removed person
    let (status, _, body) = call(&app, get_req("/api/me")).await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    assert_eq!(serde_json::from_slice::<Value>(&body).unwrap()["error"], "no-session");
    let (status, headers, _) = call(&app, with_cookie("/api/me", "hub_me=old")).await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    assert!(headers[header::SET_COOKIE].to_str().unwrap().contains("Max-Age=0"), "an expired session is forgotten");
    let (status, _, _) = call(&app, with_cookie("/api/me", "hub_me=gone")).await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    let (status, _, _) = call(&app, with_cookie("/api/me", "hub_me=bad;value")).await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);

    // the window opens nothing else: the IT pages and the feed still need the password
    for path in ["/api/feed", "/api/status", "/uz/platforms", "/uz"] {
        let (status, _, _) = call(&app, with_cookie(path, "hub_me=sess1")).await;
        assert_eq!(status, StatusCode::UNAUTHORIZED, "{path}");
    }

    // sign out on this device
    let (status, headers, _) = call(&app, Request::post("/api/me/logout").body(Body::empty()).unwrap()).await;
    assert_eq!(status, StatusCode::NO_CONTENT);
    assert!(headers[header::SET_COOKIE].to_str().unwrap().contains("Max-Age=0"));
}

#[tokio::test]
async fn a_wrong_hub_key_is_unavailable_not_expired() {
    let up = upstream().await;
    let mgmg = format!("{}/mgmg", up.base);
    let app = app(env(&[("MGMG_API_URL", &mgmg), ("HUB_FEED_SECRET", "wrong")]));
    let (status, headers, _) = call(&app, get_req("/enter?t=good")).await;
    assert_eq!(status, StatusCode::SEE_OTHER);
    assert_eq!(headers[header::LOCATION], "/uz/me?e=unavailable");
    let (status, headers, _) = call(&app, with_cookie("/api/me", "hub_me=sess1")).await;
    assert_eq!(status, StatusCode::BAD_GATEWAY);
    assert!(headers.get(header::SET_COOKIE).is_none(), "the person's session is kept: the Hub's key is at fault");
    let unset = app_without_feed();
    let (_, headers, _) = call(&unset, get_req("/enter?t=good")).await;
    assert_eq!(headers[header::LOCATION], "/uz/me?e=unavailable");
}

fn app_without_feed() -> Router {
    app(env(&[]))
}
