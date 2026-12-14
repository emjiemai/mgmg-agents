//! The web pages: the static export in `web/out`, compiled into the binary (read from disk in
//! debug builds, so `npm run build` + `cargo run` shows the latest pages without a rebuild).
//!
//! Every page exists once per language (`/uz/…`, `/en/…`, `/ru/…`). `/` and the addresses of the
//! first version (`/platforms`, …) redirect to the visitor's language.

use axum::body::Body;
use axum::http::{HeaderMap, HeaderValue, Method, StatusCode, Uri, header};
use axum::response::{IntoResponse, Response};
use percent_encoding::percent_decode_str;
use rust_embed::{EmbeddedFile, RustEmbed};

#[derive(RustEmbed)]
#[folder = "web/out/"]
#[allow_missing = true]
pub struct Pages;

pub const LANGS: [&str; 3] = ["uz", "en", "ru"];
pub const DEFAULT_LANG: &str = "uz";
const APP_ROUTES: [&str; 7] = ["platforms", "map", "automations", "access", "changes", "settings", "me"];

/// Were the pages built before the server was compiled?
pub fn embedded() -> bool {
    Pages::get("index.html").is_some()
}

pub fn cookie<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> {
    headers
        .get_all(header::COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(';'))
        .filter_map(|pair| pair.trim().split_once('='))
        .find(|(key, _)| *key == name)
        .map(|(_, value)| value.trim())
}

/// The visitor's saved language, or Uzbek.
pub fn saved_lang(headers: &HeaderMap) -> &'static str {
    let saved = cookie(headers, "hub_lang");
    LANGS.into_iter().find(|l| Some(*l) == saved).unwrap_or(DEFAULT_LANG)
}

fn saved_theme(headers: &HeaderMap) -> Option<&'static str> {
    let saved = cookie(headers, "hub_theme")?;
    ["light", "dark", "system"].into_iter().find(|t| *t == saved)
}

fn html_lang(lang: &str) -> &'static str {
    match lang {
        "en" => "en",
        "ru" => "ru",
        _ => "uz-Cyrl",
    }
}

fn redirect(location: &str) -> Response {
    let mut response = StatusCode::FOUND.into_response();
    if let Ok(value) = HeaderValue::from_str(location) {
        response.headers_mut().insert(header::LOCATION, value);
    }
    response.headers_mut().insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    response
}

fn find(path: &str) -> Option<(String, EmbeddedFile)> {
    [path.to_string(), format!("{path}.html"), format!("{path}/index.html")]
        .into_iter()
        .find_map(|candidate| Pages::get(&candidate).map(|file| (candidate, file)))
}

fn content_type(name: &str, file: &EmbeddedFile) -> String {
    let mime = file.metadata.mimetype();
    let textual = mime.starts_with("text/")
        || mime == "application/javascript"
        || mime == "application/json"
        || mime == "image/svg+xml";
    if textual && !mime.contains("charset") {
        format!("{mime}; charset=utf-8")
    } else if name.ends_with(".txt") {
        "text/plain; charset=utf-8".into()
    } else {
        mime.to_string()
    }
}

fn cache_control(name: &str) -> &'static str {
    if name.starts_with("_next/static/") {
        // file names carry a content hash
        "public, max-age=31536000, immutable"
    } else if name.ends_with(".html") || name.ends_with(".txt") {
        // pages and their navigation payloads change with every deploy
        "no-cache"
    } else {
        "public, max-age=3600"
    }
}

fn etag(file: &EmbeddedFile) -> String {
    let hash = file.metadata.sha256_hash();
    let hex: String = hash[..12].iter().map(|b| format!("{b:02x}")).collect();
    format!("\"{hex}\"")
}

/// Pages are built with Uzbek markup defaults; set the page's real language and the visitor's
/// appearance before the first byte reaches the browser.
fn personalise(html: &[u8], lang: &str, theme: Option<&str>) -> Vec<u8> {
    let mut text = String::from_utf8_lossy(html).into_owned();
    text = text.replacen("<html lang=\"uz-Cyrl\"", &format!("<html lang=\"{}\"", html_lang(lang)), 1);
    if let Some(theme) = theme {
        text = text.replacen("data-theme=\"system\"", &format!("data-theme=\"{theme}\""), 1);
    }
    text.into_bytes()
}

fn file_response(name: &str, file: EmbeddedFile, request: &HeaderMap, status: StatusCode) -> Response {
    let mut builder = Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, content_type(name, &file))
        .header(header::CACHE_CONTROL, cache_control(name));

    if name.ends_with(".html") {
        let lang =
            name.split('/').next().and_then(|first| LANGS.into_iter().find(|l| first.trim_end_matches(".html") == *l));
        let body = personalise(&file.data, lang.unwrap_or(DEFAULT_LANG), saved_theme(request));
        builder = builder.header(header::VARY, "Cookie");
        return builder.body(Body::from(body)).unwrap_or_else(|_| StatusCode::INTERNAL_SERVER_ERROR.into_response());
    }

    let tag = etag(&file);
    let matches = request
        .get(header::IF_NONE_MATCH)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v.split(',').any(|t| t.trim() == tag));
    builder = builder.header(header::ETAG, &tag);
    if matches && status == StatusCode::OK {
        return builder
            .status(StatusCode::NOT_MODIFIED)
            .body(Body::empty())
            .unwrap_or_else(|_| StatusCode::NOT_MODIFIED.into_response());
    }
    builder
        .body(Body::from(file.data.into_owned()))
        .unwrap_or_else(|_| StatusCode::INTERNAL_SERVER_ERROR.into_response())
}

fn not_found(request: &HeaderMap) -> Response {
    match Pages::get("404.html") {
        Some(file) => file_response("404.html", file, request, StatusCode::NOT_FOUND),
        None => (StatusCode::NOT_FOUND, "Not found").into_response(),
    }
}

/// Serve a page or file, or redirect to the visitor's language.
pub async fn serve(method: Method, uri: Uri, headers: HeaderMap) -> Response {
    if method != Method::GET && method != Method::HEAD {
        let mut response = StatusCode::METHOD_NOT_ALLOWED.into_response();
        response.headers_mut().insert(header::ALLOW, HeaderValue::from_static("GET, HEAD"));
        return response;
    }
    let Ok(decoded) = percent_decode_str(uri.path()).decode_utf8() else {
        return not_found(&headers);
    };
    let path = decoded.trim_start_matches('/');
    if path.split('/').any(|segment| segment == ".." || segment == ".") || path.contains(['\\', '\0']) {
        return not_found(&headers);
    }
    let query = uri.query().map(|q| format!("?{q}")).unwrap_or_default();

    if path.is_empty() {
        return redirect(&format!("/{}{query}", saved_lang(&headers)));
    }
    let first = path.split('/').next().unwrap_or_default();
    if APP_ROUTES.contains(&first) {
        return redirect(&format!("/{}/{}{query}", saved_lang(&headers), path.trim_end_matches('/')));
    }
    if path.ends_with('/') {
        return redirect(&format!("/{}{query}", path.trim_end_matches('/')));
    }
    match find(path) {
        Some((name, file)) => file_response(&name, file, &headers, StatusCode::OK),
        None => not_found(&headers),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn headers(cookie: &str) -> HeaderMap {
        let mut h = HeaderMap::new();
        h.insert(header::COOKIE, HeaderValue::from_str(cookie).unwrap());
        h
    }

    #[test]
    fn reads_saved_choices() {
        assert_eq!(saved_lang(&HeaderMap::new()), "uz");
        assert_eq!(saved_lang(&headers("a=1; hub_lang=ru")), "ru");
        assert_eq!(saved_lang(&headers("hub_lang=fr")), "uz");
        assert_eq!(saved_theme(&headers("hub_theme=dark")), Some("dark"));
        assert_eq!(saved_theme(&headers("hub_theme=\"><script>")), None);
    }

    #[test]
    fn personalises_markup() {
        let html = br#"<!DOCTYPE html><html lang="uz-Cyrl" data-theme="system"><body>x</body></html>"#;
        let out = String::from_utf8(personalise(html, "en", Some("dark"))).unwrap();
        assert!(out.contains(r#"<html lang="en" data-theme="dark">"#), "{out}");
        let kept = String::from_utf8(personalise(html, "uz", None)).unwrap();
        assert!(kept.contains(r#"<html lang="uz-Cyrl" data-theme="system">"#));
    }

    #[test]
    fn caches_by_kind() {
        assert!(cache_control("_next/static/chunks/a1b2.js").contains("immutable"));
        assert_eq!(cache_control("en/platforms.html"), "no-cache");
        assert_eq!(cache_control("en/platforms.txt"), "no-cache");
    }
}
