//! `GET /api/status`: live results, connector names and configured links, cached briefly so a page
//! full of visitors costs the checked services one request every 30 seconds at most.

use std::collections::BTreeMap;
use std::sync::Arc;
use std::time::{Duration, Instant};

use serde::Serialize;
use time::OffsetDateTime;
use time::format_description::well_known::Rfc3339;
use tokio::sync::Mutex;

use crate::catalog::catalog;
use crate::checks::{Checker, ConnectorInfo, Env, LiveResult, connector_info};
use crate::links::{ResolvedLink, resolve_links};

/// Answers are reused for this long.
pub const CACHE_TTL: Duration = Duration::from_secs(30);
/// "Check now" (`?fresh=1`) still reuses an answer this young, so the button cannot be used to
/// make the server hammer the services it checks.
pub const MIN_FRESH_GAP: Duration = Duration::from_secs(5);

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StatusPayload {
    pub checked_at: String,
    pub results: BTreeMap<String, LiveResult>,
    pub connectors: Vec<ConnectorInfo>,
    pub links: BTreeMap<String, Vec<ResolvedLink>>,
}

struct Cached {
    at: Instant,
    payload: Arc<StatusPayload>,
}

pub struct StatusService {
    checker: Checker,
    env: Env,
    links: BTreeMap<String, Vec<ResolvedLink>>,
    cache: Mutex<Option<Cached>>,
}

/// An RFC 3339 timestamp with millisecond precision, as JavaScript's `Date` writes them.
pub fn now_iso() -> String {
    let now = OffsetDateTime::now_utc();
    let now = now.replace_millisecond(now.millisecond()).unwrap_or(now);
    now.format(&Rfc3339).unwrap_or_default()
}

impl StatusService {
    pub fn new(checker: Checker, env: Env) -> Self {
        let links = resolve_links(&env, &catalog().platforms);
        Self { checker, env, links, cache: Mutex::new(None) }
    }

    /// The latest answer, refreshed when older than [`CACHE_TTL`] (or [`MIN_FRESH_GAP`] when `fresh`).
    /// Concurrent callers wait for one refresh instead of each starting their own.
    pub async fn get(&self, fresh: bool) -> Arc<StatusPayload> {
        let mut cache = self.cache.lock().await;
        if let Some(cached) = cache.as_ref() {
            let limit = if fresh { MIN_FRESH_GAP } else { CACHE_TTL };
            if cached.at.elapsed() < limit {
                return cached.payload.clone();
            }
        }
        let payload = Arc::new(self.compute().await);
        *cache = Some(Cached { at: Instant::now(), payload: payload.clone() });
        payload
    }

    async fn compute(&self) -> StatusPayload {
        let platforms = &catalog().platforms;
        let checked_at = now_iso();
        let results = self.checker.run(&self.env, platforms, &checked_at).await;
        StatusPayload {
            checked_at,
            results,
            connectors: connector_info(&self.env, platforms),
            links: self.links.clone(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn timestamps_parse_in_javascript_form() {
        let at = now_iso();
        assert!(at.ends_with('Z'), "{at}");
        assert!(at.len() <= "2026-12-10T10:00:00.123Z".len(), "{at}");
    }
}
