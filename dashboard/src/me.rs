//! Personal windows (2026-12-14): every employee opens their own page from OPS Manager Bot (`/sahifa`).
//!
//! `GET /enter?t=…` takes the bot's one-time link, trades it at mgmg-api (`POST /hub/session`, with
//! `HUB_FEED_SECRET`) for a 12-hour session and keeps that in an HttpOnly cookie; `GET /api/me` asks mgmg-api
//! (`GET /hub/me`) for this person's windows with it. The Hub only carries: who sees what is decided on mgmg-api,
//! from the person's role, on every request — a removed person loses the page at once. These paths skip the IT
//! password ([`is_personal`]): the session is their key, and the browser never holds the Hub's key.

use std::collections::HashSet;
use std::sync::OnceLock;
use std::time::Duration;

use axum::Json;
use axum::extract::{Query, State};
use axum::http::{HeaderMap, HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use percent_encoding::percent_decode_str;
use serde::Deserialize;
use serde_json::{Value, json};

use crate::app::AppState;
use crate::assets::{LANGS, Pages, cookie, saved_lang};
use crate::checks::{Env, base_url};

pub const COOKIE: &str = "hub_me";
pub const SESSION_SECONDS: u64 = 12 * 3600;
/// mgmg-api waits up to 8 s for the AI's advice; the windows' own queries take a second or two.
pub const ME_TIMEOUT: Duration = Duration::from_secs(25);
const MAX_ME_BYTES: usize = 1024 * 1024;
const MAX_TOKEN: usize = 512;
const USER_AGENT: &str = "emjiem-hub/1.0 (+windows)";
const DAYS: [&str; 3] = ["7", "30", "90"];

/// Paths open without the IT password: the link, the window's API and its page (with the built files it loads).
pub fn is_personal(path: &str) -> bool {
    if matches!(path, "/enter" | "/api/me" | "/api/me/logout" | "/me" | "/icon.svg" | "/favicon.ico") {
        return true;
    }
    let mut parts = path.trim_start_matches('/').splitn(2, '/');
    if let (Some(lang), Some("me")) = (parts.next(), parts.next()) {
        return LANGS.contains(&lang);
    }
    // the window's own files only — never another page's scripts (the IT pages carry the platform catalog)
    let file = percent_decode_str(path.trim_start_matches('/')).decode_utf8_lossy();
    window_files().contains(file.as_ref())
}

/// Every built file the window loads: its pages in each language, their data files, and — followed through them —
/// each `_next/static/…` script and style they name. Found once from the built pages.
fn window_files() -> &'static HashSet<String> {
    static FILES: OnceLock<HashSet<String>> = OnceLock::new();
    FILES.get_or_init(|| {
        let mut todo: Vec<String> = Vec::new();
        for lang in LANGS {
            todo.push(format!("{lang}/me.html"));
            todo.push(format!("{lang}/me.txt"));
            let dir = format!("{lang}/me/");
            todo.extend(Pages::iter().filter(|name| name.starts_with(&dir)).map(|name| name.into_owned()));
        }
        let mut files = HashSet::new();
        while let Some(name) = todo.pop() {
            let Some(file) = Pages::get(&name) else { continue };
            if !files.insert(name) {
                continue;
            }
            todo.extend(static_refs(&String::from_utf8_lossy(&file.data)));
        }
        files
    })
}

/// The `_next/static/…` paths a page, data file or script names (without the leading slash).
fn static_refs(text: &str) -> Vec<String> {
    const MARK: &str = "_next/static/";
    let mut found = Vec::new();
    let mut rest = text;
    while let Some(at) = rest.find(MARK) {
        let tail = &rest[at..];
        let end = tail.find(|c: char| !(c.is_ascii_alphanumeric() || "_./-~@".contains(c))).unwrap_or(tail.len());
        let name = tail[..end].trim_end_matches('.');
        if name.len() > MARK.len() && !name.contains("..") {
            found.push(name.to_string());
        }
        rest = &tail[end.max(MARK.len())..];
    }
    found
}

#[derive(Debug, PartialEq, Eq)]
pub enum MeError {
    /// The link or session is forged, expired, or the link was used before.
    Expired,
    /// The person is no longer an active employee.
    Inactive,
    /// mgmg-api didn't answer properly (or the Hub has no key / address).
    Unavailable,
}

pub struct MeService {
    client: reqwest::Client,
    /// mgmg-api's address and the Hub's key.
    target: Option<(String, String)>,
    timeout: Duration,
}

impl MeService {
    pub fn from_env(env: &Env, timeout: Duration, system_proxy: bool) -> Self {
        let mut builder = reqwest::Client::builder()
            .user_agent(USER_AGENT)
            .connect_timeout(timeout)
            .redirect(reqwest::redirect::Policy::none());
        if !system_proxy {
            builder = builder.no_proxy();
        }
        let target = base_url(env, "MGMG_API_URL").and_then(|base| {
            let key = env.get("HUB_FEED_SECRET").map(|s| s.trim()).filter(|s| !s.is_empty())?;
            Some((base, key.to_string()))
        });
        Self { client: builder.build().expect("HTTP client"), target, timeout }
    }

    async fn ask(&self, request: reqwest::RequestBuilder) -> Result<Value, MeError> {
        let attempt = tokio::time::timeout(self.timeout, async {
            let mut response = request.header(reqwest::header::ACCEPT, "application/json").send().await?;
            let status = response.status();
            let mut body: Vec<u8> = Vec::new();
            while let Some(chunk) = response.chunk().await? {
                if body.len() + chunk.len() > MAX_ME_BYTES {
                    return Ok((status, None));
                }
                body.extend_from_slice(&chunk);
            }
            Ok::<_, reqwest::Error>((status, Some(body)))
        })
        .await;
        let Ok(Ok((status, body))) = attempt else { return Err(MeError::Unavailable) };
        match status.as_u16() {
            200 => {}
            401 => {
                let body: Value = body.and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or(Value::Null);
                // mgmg-api says «expired» for a person's link or session; anything else is the Hub's own key
                return Err(if body["detail"] == "expired" { MeError::Expired } else { MeError::Unavailable });
            }
            403 => return Err(MeError::Inactive),
            _ => return Err(MeError::Unavailable),
        }
        let value: Value = body.and_then(|b| serde_json::from_slice(&b).ok()).ok_or(MeError::Unavailable)?;
        if value.is_object() { Ok(value) } else { Err(MeError::Unavailable) }
    }

    /// The link's token → (session, the person's language).
    pub async fn session(&self, token: &str) -> Result<(String, String), MeError> {
        let Some((base, key)) = &self.target else { return Err(MeError::Unavailable) };
        let value = self
            .ask(self.client.post(format!("{base}/hub/session")).bearer_auth(key).json(&json!({"token": token})))
            .await?;
        let session =
            value["session"].as_str().filter(|s| !s.is_empty() && s.len() <= MAX_TOKEN).ok_or(MeError::Unavailable)?;
        let lang = value["lang"].as_str().filter(|l| LANGS.contains(l)).unwrap_or("uz");
        Ok((session.to_string(), lang.to_string()))
    }

    /// This person's windows (`days`, `lang` and `day` already checked).
    pub async fn window(
        &self,
        session: &str,
        days: &str,
        lang: Option<&str>,
        day: Option<&str>,
    ) -> Result<Value, MeError> {
        let Some((base, key)) = &self.target else { return Err(MeError::Unavailable) };
        let mut query = vec![("days", days)];
        if let Some(lang) = lang {
            query.push(("lang", lang));
        }
        if let Some(day) = day {
            query.push(("day", day));
        }
        let request =
            self.client.get(format!("{base}/hub/me")).bearer_auth(key).header("x-hub-session", session).query(&query);
        self.ask(request).await
    }
}

fn session_cookie(value: &str, max_age: u64) -> HeaderValue {
    HeaderValue::from_str(&format!("{COOKIE}={value}; Max-Age={max_age}; Path=/; HttpOnly; Secure; SameSite=Lax"))
        .unwrap_or_else(|_| HeaderValue::from_static("hub_me=; Max-Age=0; Path=/; HttpOnly; Secure; SameSite=Lax"))
}

fn see_other(location: &str) -> Response {
    let mut response = StatusCode::SEE_OTHER.into_response();
    let headers = response.headers_mut();
    if let Ok(value) = HeaderValue::from_str(location) {
        headers.insert(header::LOCATION, value);
    }
    headers.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    headers.insert(header::REFERRER_POLICY, HeaderValue::from_static("no-referrer"));
    response
}

/// A session value as mgmg-api makes it: base64url, one dot — anything else is never sent on.
fn plausible(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= MAX_TOKEN
        && value.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_' || b == b'.')
}

#[derive(Deserialize)]
pub struct EnterQuery {
    t: Option<String>,
}

/// `GET /enter?t=…`: the bot's link → a session cookie → the person's page. A spent or broken link lands on the
/// page with a note to ask the bot again.
pub async fn enter(State(state): State<AppState>, headers: HeaderMap, Query(query): Query<EnterQuery>) -> Response {
    let lang = saved_lang(&headers);
    let token = query.t.unwrap_or_default();
    if !plausible(&token) {
        return see_other(&format!("/{lang}/me?e=expired"));
    }
    match state.me.session(&token).await {
        Ok((session, own_lang)) => {
            let mut response = see_other(&format!("/{own_lang}/me"));
            response.headers_mut().insert(header::SET_COOKIE, session_cookie(&session, SESSION_SECONDS));
            response
        }
        Err(MeError::Expired) => see_other(&format!("/{lang}/me?e=expired")),
        Err(MeError::Inactive) => see_other(&format!("/{lang}/me?e=inactive")),
        Err(MeError::Unavailable) => see_other(&format!("/{lang}/me?e=unavailable")),
    }
}

#[derive(Deserialize)]
pub struct MeQuery {
    days: Option<String>,
    lang: Option<String>,
    /// The work process's day (2026-12-15): `YYYY-MM-DD`; mgmg-api keeps it to the last 14 days.
    day: Option<String>,
}

/// A calendar day as the page sends it — anything else is never sent on.
fn plain_day(value: &str) -> bool {
    let bytes = value.as_bytes();
    bytes.len() == 10
        && bytes.iter().enumerate().all(|(i, b)| if i == 4 || i == 7 { *b == b'-' } else { b.is_ascii_digit() })
}

fn json_answer(status: StatusCode, body: Value, clear: bool) -> Response {
    let mut response = (status, [(header::CACHE_CONTROL, "no-store")], Json(body)).into_response();
    if clear {
        response.headers_mut().insert(header::SET_COOKIE, session_cookie("", 0));
    }
    response
}

/// `GET /api/me`: this person's windows, read with their session.
pub async fn me(State(state): State<AppState>, headers: HeaderMap, Query(query): Query<MeQuery>) -> Response {
    let Some(session) = cookie(&headers, COOKIE).filter(|s| plausible(s)) else {
        return json_answer(StatusCode::UNAUTHORIZED, json!({"error": "no-session"}), false);
    };
    let days = query.days.as_deref().filter(|d| DAYS.contains(d)).unwrap_or("30");
    let lang = query.lang.as_deref().filter(|l| LANGS.contains(l));
    let day = query.day.as_deref().filter(|d| plain_day(d));
    match state.me.window(session, days, lang, day).await {
        Ok(value) => json_answer(StatusCode::OK, value, false),
        Err(MeError::Expired) => json_answer(StatusCode::UNAUTHORIZED, json!({"error": "expired"}), true),
        Err(MeError::Inactive) => json_answer(StatusCode::FORBIDDEN, json!({"error": "inactive"}), true),
        Err(MeError::Unavailable) => json_answer(StatusCode::BAD_GATEWAY, json!({"error": "unavailable"}), false),
    }
}

/// `POST /api/me/logout`: forget the session on this device.
pub async fn logout() -> Response {
    let mut response = StatusCode::NO_CONTENT.into_response();
    response.headers_mut().insert(header::SET_COOKIE, session_cookie("", 0));
    response.headers_mut().insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    response
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_window_paths_are_personal() {
        for open in ["/enter", "/api/me", "/api/me/logout", "/me", "/uz/me", "/ru/me"] {
            assert!(is_personal(open), "{open}");
        }
        for gated in [
            "/",
            "/uz",
            "/uz/platforms",
            "/api/feed",
            "/api/status",
            "/fr/me",
            "/uz/me/x",
            "/api/meta",
            "/enter/x",
            "/_next/static/chunks/not-the-windows.js",
            "/_next/static/../uz.html",
        ] {
            assert!(!is_personal(gated), "{gated}");
        }
    }

    #[test]
    fn the_window_opens_exactly_the_files_its_pages_name() {
        let html = r#"<script src="/_next/static/chunks/a1-b.js"></script><link href="/_next/static/chunks/c.css"/>"#;
        assert_eq!(static_refs(html), ["_next/static/chunks/a1-b.js", "_next/static/chunks/c.css"]);
        assert_eq!(static_refs(r#"["/_next/static/chunks/x.js\",":HL"]"#), ["_next/static/chunks/x.js"]);
        assert!(static_refs("_next/static/ and _next/static/../secret").is_empty());
        // with the pages built: their data files and every script they name are open, the IT pages' are not
        if Pages::get("uz/me.html").is_some() {
            let html = String::from_utf8_lossy(&Pages::get("uz/me.html").unwrap().data).into_owned();
            for name in static_refs(&html) {
                assert!(is_personal(&format!("/{name}")), "{name}");
            }
            assert!(is_personal("/uz/me.txt"));
            let it_page = String::from_utf8_lossy(&Pages::get("uz/platforms.html").unwrap().data).into_owned();
            let only_it: Vec<String> =
                static_refs(&it_page).into_iter().filter(|n| !html.contains(n.as_str())).collect();
            assert!(!only_it.is_empty(), "the IT pages load scripts of their own");
            for name in only_it {
                assert!(!is_personal(&format!("/{name}")), "{name}");
            }
        }
    }

    #[test]
    fn only_plausible_tokens_are_sent_on() {
        assert!(plausible("eyJ0Ijo1fQ.abc-_"));
        assert!(!plausible(""));
        assert!(!plausible("a b"));
        assert!(!plausible("a;b=c"));
        assert!(!plausible(&"a".repeat(MAX_TOKEN + 1)));
    }

    #[test]
    fn the_cookie_is_http_only_and_secure() {
        let set = session_cookie("abc.def", SESSION_SECONDS);
        let text = set.to_str().unwrap();
        for part in ["hub_me=abc.def", "Max-Age=43200", "Path=/", "HttpOnly", "Secure", "SameSite=Lax"] {
            assert!(text.contains(part), "{text}");
        }
    }
}
