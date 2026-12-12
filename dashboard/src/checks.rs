//! Live checks. The rules, the same as the Command Center's own:
//! - read-only: only GET, never a body, never a write;
//! - only addresses from the server's own settings (no visitor input ever reaches a URL);
//! - every check has a time limit and a body-size limit, and can never fail the request;
//! - no keys: the services checked expose public health endpoints.

use std::collections::{BTreeMap, HashMap};
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::Value;
use tokio::task::JoinSet;

use crate::catalog::{Platform, Probe};

/// The server's settings: environment variables by name.
pub type Env = HashMap<String, String>;

pub const CHECK_TIMEOUT: Duration = Duration::from_secs(4);
pub const MAX_BODY_BYTES: usize = 64 * 1024;
const USER_AGENT: &str = "emjiem-hub/1.0 (+health-check)";

/// What a live check found. `Unknown` means the check itself could not run: it never changes a status.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum LiveState {
    Up,
    Degraded,
    Down,
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LiveResult {
    pub state: LiveState,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub latency_ms: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub age_minutes: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
    pub checked_at: String,
    /// Authoritative checks decide a status both ways; the others can only make it worse.
    pub authoritative: bool,
}

/// A connector and whether it is configured. Names only: values never leave the server.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ConnectorInfo {
    pub id: String,
    pub env: Option<String>,
    pub configured: bool,
    pub platform_ids: Vec<String>,
}

/// One HTTP answer, already cut down to what the readers need.
#[derive(Debug, Clone, PartialEq)]
pub struct Fetched {
    pub ok: bool,
    pub status: u16,
    pub json: Option<Value>,
    pub latency_ms: u64,
    pub error: Option<&'static str>,
}

impl Fetched {
    pub fn json(status: u16, json: Value) -> Self {
        Self { ok: (200..300).contains(&status), status, json: Some(json), latency_ms: 12, error: None }
    }

    pub fn failed(error: &'static str) -> Self {
        Self { ok: false, status: 0, json: None, latency_ms: 4000, error: Some(error) }
    }
}

/// A configured base URL, or `None`. Only http(s); query, fragment and trailing slashes removed.
pub fn base_url(env: &Env, name: &str) -> Option<String> {
    let raw = env.get(name)?.trim();
    if raw.is_empty() {
        return None;
    }
    let mut url = url::Url::parse(raw).ok()?;
    if url.scheme() != "https" && url.scheme() != "http" {
        return None;
    }
    url.set_query(None);
    url.set_fragment(None);
    Some(url.as_str().trim_end_matches('/').to_string())
}

/// Vendor status pages are on unless `HUB_PUBLIC_STATUS=off`.
pub fn public_status_enabled(env: &Env) -> bool {
    env.get("HUB_PUBLIC_STATUS").map(|v| v.trim()) != Some("off")
}

fn result(state: LiveState, checked_at: &str, authoritative: bool) -> LiveResult {
    LiveResult {
        state,
        latency_ms: None,
        age_minutes: None,
        detail: None,
        checked_at: checked_at.to_string(),
        authoritative,
    }
}

fn with_detail(mut r: LiveResult, detail: impl Into<String>) -> LiveResult {
    r.detail = Some(detail.into());
    r
}

/// A service's `/health` answer (MGMG: `{status, database}`; OMAI and the SAP gateway: `{ok}`).
pub fn read_health(fetched: &Fetched, checked_at: &str) -> LiveResult {
    let mut base = result(LiveState::Down, checked_at, false);
    base.latency_ms = Some(fetched.latency_ms);
    if let Some(error) = fetched.error {
        return with_detail(base, error);
    }
    if !fetched.ok {
        return with_detail(base, format!("HTTP {}", fetched.status));
    }
    let Some(body) = fetched.json.as_ref().and_then(Value::as_object) else {
        return with_detail(LiveResult { state: LiveState::Degraded, ..base }, "not JSON");
    };
    let status = body.get("status").and_then(Value::as_str);
    let database_down = body.get("database") == Some(&Value::Bool(false));
    if status == Some("degraded") || database_down {
        let detail = if database_down { "database unreachable" } else { "degraded" };
        return with_detail(LiveResult { state: LiveState::Degraded, ..base }, detail);
    }
    if status == Some("ok") || body.get("ok") == Some(&Value::Bool(true)) {
        return LiveResult { state: LiveState::Up, ..base };
    }
    with_detail(LiveResult { state: LiveState::Degraded, ..base }, "unexpected answer")
}

/// OMAI `/health` → `sources: [{source, age_minutes, stale, last_error}]`.
pub fn read_omai_source(fetched: &Fetched, source: &str, checked_at: &str) -> LiveResult {
    let unknown = |detail: &str| with_detail(result(LiveState::Unknown, checked_at, true), detail);
    if fetched.error.is_some() || !fetched.ok {
        return unknown("OMAI not reachable");
    }
    let Some(sources) = fetched.json.as_ref().and_then(|j| j.get("sources")).and_then(Value::as_array) else {
        return unknown("no sources");
    };
    let Some(row) =
        sources.iter().filter_map(Value::as_object).find(|r| r.get("source").and_then(Value::as_str) == Some(source))
    else {
        return unknown("source not listed");
    };
    let Some(age) = row.get("age_minutes").and_then(Value::as_f64) else {
        return with_detail(result(LiveState::Degraded, checked_at, true), "never synced");
    };
    let stale = row.get("stale") == Some(&Value::Bool(true));
    let mut r = result(if stale { LiveState::Degraded } else { LiveState::Up }, checked_at, true);
    r.age_minutes = Some(age);
    if stale {
        r.detail = Some("stale".into());
    }
    r
}

/// Atlassian Statuspage: `status.indicator` is none | minor | maintenance | major | critical.
pub fn read_statuspage(fetched: &Fetched, checked_at: &str) -> LiveResult {
    let mut base = result(LiveState::Unknown, checked_at, true);
    base.latency_ms = Some(fetched.latency_ms);
    if fetched.error.is_some() || !fetched.ok {
        return with_detail(base, "status page not reachable");
    }
    let status = fetched.json.as_ref().and_then(|j| j.get("status")).and_then(Value::as_object);
    let indicator = status.and_then(|s| s.get("indicator")).and_then(Value::as_str);
    let description = status.and_then(|s| s.get("description")).and_then(Value::as_str).map(str::to_string);
    let state = match indicator {
        Some("none") => LiveState::Up,
        Some("minor" | "maintenance") => LiveState::Degraded,
        Some("major" | "critical") => LiveState::Down,
        _ => return with_detail(base, "unexpected answer"),
    };
    LiveResult { state, detail: description, ..base }
}

/// The address a probe reads, if the server is configured for it.
pub fn probe_url(probe: &Probe, env: &Env) -> Option<String> {
    match probe {
        Probe::Health { env: name, path } => base_url(env, name).map(|base| format!("{base}{path}")),
        Probe::OmaiSource { .. } => base_url(env, "OMAI_API_URL").map(|base| format!("{base}/health")),
        Probe::Statuspage { url } => public_status_enabled(env).then(|| url.clone()),
    }
}

/// Which connectors exist, in catalog order, and whether each is configured.
pub fn connector_info(env: &Env, platforms: &[Platform]) -> Vec<ConnectorInfo> {
    let mut out: Vec<ConnectorInfo> = Vec::new();
    for platform in platforms {
        let Some(probe) = &platform.probe else { continue };
        let (key, env_name) = match probe {
            Probe::Health { env, .. } => (env.as_str(), Some(env.clone())),
            Probe::OmaiSource { .. } => ("OMAI_API_URL", Some("OMAI_API_URL".to_string())),
            Probe::Statuspage { .. } => ("public-status", None),
        };
        match out.iter_mut().find(|c| c.id == key) {
            Some(info) => info.platform_ids.push(platform.id.clone()),
            None => out.push(ConnectorInfo {
                id: key.to_string(),
                env: env_name,
                configured: probe_url(probe, env).is_some(),
                platform_ids: vec![platform.id.clone()],
            }),
        }
    }
    out
}

/// Reads health endpoints with a shared HTTP client.
#[derive(Clone)]
pub struct Checker {
    client: reqwest::Client,
    timeout: Duration,
    system_proxy: bool,
}

impl Default for Checker {
    fn default() -> Self {
        Self::new(CHECK_TIMEOUT, true)
    }
}

impl Checker {
    /// `system_proxy`: honour HTTP(S)_PROXY from the environment (production); off in tests.
    pub fn new(timeout: Duration, system_proxy: bool) -> Self {
        let mut builder = reqwest::Client::builder().user_agent(USER_AGENT).connect_timeout(timeout);
        if !system_proxy {
            builder = builder.no_proxy();
        }
        Self { client: builder.build().expect("HTTP client"), timeout, system_proxy }
    }

    /// Whether this checker honours HTTP(S)_PROXY (the feed client follows the same choice).
    pub fn uses_system_proxy(&self) -> bool {
        self.system_proxy
    }

    /// GET a URL as JSON, within the time limit, reading at most [`MAX_BODY_BYTES`]. Never fails.
    pub async fn get_json(&self, url: &str) -> Fetched {
        let started = Instant::now();
        let attempt = tokio::time::timeout(self.timeout, async {
            let mut response = self.client.get(url).header(reqwest::header::ACCEPT, "application/json").send().await?;
            let status = response.status();
            let mut body: Vec<u8> = Vec::new();
            while let Some(chunk) = response.chunk().await? {
                let room = MAX_BODY_BYTES - body.len();
                body.extend_from_slice(&chunk[..chunk.len().min(room)]);
                if body.len() >= MAX_BODY_BYTES {
                    break;
                }
            }
            Ok::<_, reqwest::Error>((status, body))
        })
        .await;
        let latency_ms = u64::try_from(started.elapsed().as_millis()).unwrap_or(u64::MAX);
        match attempt {
            Err(_) => Fetched { latency_ms, ..Fetched::failed("timeout") },
            Ok(Err(error)) => {
                Fetched { latency_ms, ..Fetched::failed(if error.is_timeout() { "timeout" } else { "unreachable" }) }
            }
            Ok(Ok((status, body))) => Fetched {
                ok: status.is_success(),
                status: status.as_u16(),
                json: serde_json::from_slice(&body).ok(),
                latency_ms,
                error: None,
            },
        }
    }

    /// Run every configured check in parallel. Each URL is fetched once even when several platforms read it.
    pub async fn run(&self, env: &Env, platforms: &[Platform], checked_at: &str) -> BTreeMap<String, LiveResult> {
        let mut plans: Vec<(&Platform, &Probe, String)> = Vec::new();
        let mut fetches = JoinSet::new();
        let mut started: Vec<String> = Vec::new();
        for platform in platforms {
            let Some(probe) = &platform.probe else { continue };
            let Some(url) = probe_url(probe, env) else { continue };
            if !started.contains(&url) {
                started.push(url.clone());
                let checker = self.clone();
                let target = url.clone();
                fetches.spawn(async move {
                    let fetched = checker.get_json(&target).await;
                    (target, fetched)
                });
            }
            plans.push((platform, probe, url));
        }

        let mut answers: HashMap<String, Fetched> = HashMap::new();
        while let Some(joined) = fetches.join_next().await {
            if let Ok((url, fetched)) = joined {
                answers.insert(url, fetched);
            }
        }

        let mut results = BTreeMap::new();
        for (platform, probe, url) in plans {
            let fetched = answers.get(&url).cloned().unwrap_or_else(|| Fetched::failed("unreachable"));
            let live = match probe {
                Probe::Health { .. } => read_health(&fetched, checked_at),
                Probe::OmaiSource { source } => read_omai_source(&fetched, source, checked_at),
                Probe::Statuspage { .. } => read_statuspage(&fetched, checked_at),
            };
            results.insert(platform.id.clone(), live);
        }
        results
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    const AT: &str = "2026-12-10T10:00:00Z";

    fn env(pairs: &[(&str, &str)]) -> Env {
        pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect()
    }

    #[test]
    fn base_url_accepts_only_http() {
        let e = env(&[
            ("A", " https://api.example.com/ "),
            ("B", "ftp://x"),
            ("C", "not a url"),
            ("D", "http://h:8080/v1/?q=1#x"),
            ("E", ""),
        ]);
        assert_eq!(base_url(&e, "A").as_deref(), Some("https://api.example.com"));
        assert_eq!(base_url(&e, "B"), None);
        assert_eq!(base_url(&e, "C"), None);
        assert_eq!(base_url(&e, "D").as_deref(), Some("http://h:8080/v1"));
        assert_eq!(base_url(&e, "E"), None);
        assert_eq!(base_url(&e, "MISSING"), None);
    }

    #[test]
    fn reads_health_answers() {
        assert_eq!(
            read_health(&Fetched::json(200, json!({"status": "ok", "database": true})), AT).state,
            LiveState::Up
        );
        assert_eq!(read_health(&Fetched::json(200, json!({"ok": true})), AT).state, LiveState::Up);
        let db = read_health(&Fetched::json(200, json!({"status": "ok", "database": false})), AT);
        assert_eq!((db.state, db.detail.as_deref()), (LiveState::Degraded, Some("database unreachable")));
        assert_eq!(read_health(&Fetched::json(200, json!({"status": "degraded"})), AT).state, LiveState::Degraded);
        let http = read_health(&Fetched::json(503, json!({})), AT);
        assert_eq!((http.state, http.detail.as_deref()), (LiveState::Down, Some("HTTP 503")));
        let timeout = read_health(&Fetched::failed("timeout"), AT);
        assert_eq!((timeout.state, timeout.detail.as_deref()), (LiveState::Down, Some("timeout")));
        let html = read_health(&Fetched { json: None, ..Fetched::json(200, json!(null)) }, AT);
        assert_eq!((html.state, html.detail.as_deref()), (LiveState::Degraded, Some("not JSON")));
        assert!(!read_health(&Fetched::json(200, json!({"ok": true})), AT).authoritative);
    }

    #[test]
    fn reads_omai_freshness() {
        let body = json!({"ok": true, "sources": [
            {"source": "sap", "age_minutes": 18000, "stale": true},
            {"source": "1c", "age_minutes": 12.5, "stale": false},
            {"source": "billz", "age_minutes": null},
        ]});
        let sap = read_omai_source(&Fetched::json(200, body.clone()), "sap", AT);
        assert_eq!((sap.state, sap.detail.as_deref(), sap.authoritative), (LiveState::Degraded, Some("stale"), true));
        let onec = read_omai_source(&Fetched::json(200, body.clone()), "1c", AT);
        assert_eq!((onec.state, onec.age_minutes), (LiveState::Up, Some(12.5)));
        assert_eq!(
            read_omai_source(&Fetched::json(200, body.clone()), "billz", AT).detail.as_deref(),
            Some("never synced")
        );
        assert_eq!(read_omai_source(&Fetched::json(200, body), "other", AT).state, LiveState::Unknown);
        assert_eq!(read_omai_source(&Fetched::failed("timeout"), "sap", AT).state, LiveState::Unknown);
    }

    #[test]
    fn reads_status_pages() {
        let page =
            |indicator: &str| Fetched::json(200, json!({"status": {"indicator": indicator, "description": "x"}}));
        assert_eq!(read_statuspage(&page("none"), AT).state, LiveState::Up);
        assert_eq!(read_statuspage(&page("minor"), AT).state, LiveState::Degraded);
        assert_eq!(read_statuspage(&page("maintenance"), AT).state, LiveState::Degraded);
        assert_eq!(read_statuspage(&page("critical"), AT).state, LiveState::Down);
        assert_eq!(read_statuspage(&page("weird"), AT).state, LiveState::Unknown);
        assert_eq!(read_statuspage(&Fetched::failed("unreachable"), AT).state, LiveState::Unknown);
    }

    #[test]
    fn serializes_like_the_web_types() {
        let r = read_omai_source(
            &Fetched::json(200, json!({"sources": [{"source": "sap", "age_minutes": 5, "stale": false}]})),
            "sap",
            AT,
        );
        assert_eq!(
            serde_json::to_value(r).unwrap(),
            json!({"state": "up", "ageMinutes": 5.0, "checkedAt": AT, "authoritative": true})
        );
    }

    #[test]
    fn connectors_report_names_never_values() {
        let platforms = &crate::catalog::catalog().platforms;
        let info = connector_info(&env(&[("MGMG_API_URL", "https://secret.example.com")]), platforms);
        let mgmg = info.iter().find(|c| c.id == "MGMG_API_URL").unwrap();
        assert!(mgmg.configured);
        assert!(!info.iter().find(|c| c.id == "OMAI_API_URL").unwrap().configured);
        assert!(!serde_json::to_string(&info).unwrap().contains("secret"));
        let off = connector_info(&env(&[("HUB_PUBLIC_STATUS", "off")]), platforms);
        assert!(!off.iter().find(|c| c.id == "public-status").unwrap().configured);
    }
}
