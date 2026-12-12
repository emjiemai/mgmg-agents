//! `GET /api/feed`: the Command Center's own counts and times (mgmg-api `GET /hub/feed`) — data freshness, the
//! scheduled jobs day by day, actions and errors per day, the bot's traffic, the work done, the latest changes.
//!
//! The same rules as the live checks: only the address from the server's settings, a time limit, a size limit, and
//! it never fails the request. The key (`HUB_FEED_SECRET`) is sent only to that address, never redirected, never
//! echoed back. One fetch a minute at most whoever asks; when the feed stops answering, the last good answer is
//! still shown for a while, marked stale.

use std::sync::Arc;
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::Value;
use tokio::sync::Mutex;

use crate::checks::{Env, base_url};
use crate::status::now_iso;

/// Answers are reused for this long (the pages poll every minute).
pub const FEED_TTL: Duration = Duration::from_secs(60);
/// The feed runs a few dozen small queries; it normally answers in well under a second.
pub const FEED_TIMEOUT: Duration = Duration::from_secs(12);
pub const MAX_FEED_BYTES: usize = 2 * 1024 * 1024;
/// A good answer is still shown, marked stale, this long after the feed stops answering.
pub const KEEP_STALE: Duration = Duration::from_secs(30 * 60);
/// The feed format this Hub reads.
pub const FEED_VERSION: u64 = 1;
const USER_AGENT: &str = "emjiem-hub/1.0 (+feed)";

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FeedPayload {
    /// A feed is shown (fresh or stale).
    pub available: bool,
    /// Why the last attempt failed: not-configured | not-enabled | refused | timeout | unreachable | http-error |
    /// too-large | bad-answer.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reason: Option<&'static str>,
    /// When the feed shown was fetched.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub fetched_at: Option<String>,
    pub stale: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub feed: Option<Arc<Value>>,
}

impl FeedPayload {
    fn missing(reason: &'static str) -> Self {
        Self { available: false, reason: Some(reason), fetched_at: None, stale: false, feed: None }
    }
}

struct Good {
    at: Instant,
    fetched_at: String,
    feed: Arc<Value>,
}

struct Cached {
    attempt: Instant,
    payload: Arc<FeedPayload>,
    good: Option<Good>,
}

pub struct FeedService {
    client: reqwest::Client,
    target: Option<(String, String)>,
    timeout: Duration,
    cache: Mutex<Option<Cached>>,
}

/// `{MGMG_API_URL}/hub/feed` and the key, when both are set.
pub fn feed_target(env: &Env) -> Option<(String, String)> {
    let base = base_url(env, "MGMG_API_URL")?;
    let secret = env.get("HUB_FEED_SECRET").map(|s| s.trim()).filter(|s| !s.is_empty())?;
    Some((format!("{base}/hub/feed"), secret.to_string()))
}

impl FeedService {
    /// `system_proxy`: honour HTTP(S)_PROXY from the environment (production); off in tests.
    pub fn from_env(env: &Env, timeout: Duration, system_proxy: bool) -> Self {
        let mut builder = reqwest::Client::builder()
            .user_agent(USER_AGENT)
            .connect_timeout(timeout)
            .redirect(reqwest::redirect::Policy::none());
        if !system_proxy {
            builder = builder.no_proxy();
        }
        Self {
            client: builder.build().expect("HTTP client"),
            target: feed_target(env),
            timeout,
            cache: Mutex::new(None),
        }
    }

    pub fn configured(&self) -> bool {
        self.target.is_some()
    }

    /// One word for the open health check — never data: `not-configured`, `not-checked` (nothing asked yet),
    /// `checking` (a fetch is under way), `ok`, `partial` (answered, but some sections failed on mgmg-api — its
    /// `problems`), or the last failure's reason (also when an older answer is shown).
    /// Never waits for a fetch, so the host's health check stays instant.
    pub fn health_word(&self) -> &'static str {
        if self.target.is_none() {
            return "not-configured";
        }
        match self.cache.try_lock() {
            Err(_) => "checking",
            Ok(cache) => match cache.as_ref() {
                None => "not-checked",
                Some(cached) if cached.payload.available && !cached.payload.stale => {
                    let problems =
                        cached.payload.feed.as_ref().and_then(|f| f.get("problems")).and_then(Value::as_array);
                    if problems.is_some_and(|p| !p.is_empty()) { "partial" } else { "ok" }
                }
                Some(cached) => cached.payload.reason.unwrap_or("bad-answer"),
            },
        }
    }

    /// At start: fetch once, so the first page and the health check have an answer; while that fails (mgmg-api
    /// may still be deploying) try again after 1, 2, 4, 8 and 16 minutes, then leave it to the pages.
    pub async fn warm_up(self: Arc<Self>, first_wait: Duration) {
        if self.target.is_none() {
            return;
        }
        let mut wait = first_wait;
        for attempt in 0..6 {
            if attempt > 0 {
                tokio::time::sleep(wait).await;
                wait *= 2;
            }
            let payload = self.get().await;
            if payload.available && !payload.stale {
                return;
            }
        }
    }

    /// The latest answer, fetched again when older than [`FEED_TTL`]; concurrent callers share one fetch.
    pub async fn get(&self) -> Arc<FeedPayload> {
        if self.target.is_none() {
            return Arc::new(FeedPayload::missing("not-configured"));
        }
        let mut cache = self.cache.lock().await;
        if let Some(cached) = cache.as_ref()
            && cached.attempt.elapsed() < FEED_TTL
        {
            return cached.payload.clone();
        }
        let previous = cache.take().and_then(|c| c.good).filter(|g| g.at.elapsed() < KEEP_STALE);
        let (payload, good) = match self.fetch().await {
            Ok(value) => {
                let fetched_at = now_iso();
                let feed = Arc::new(value);
                let payload = FeedPayload {
                    available: true,
                    reason: None,
                    fetched_at: Some(fetched_at.clone()),
                    stale: false,
                    feed: Some(feed.clone()),
                };
                (payload, Some(Good { at: Instant::now(), fetched_at, feed }))
            }
            Err(reason) => match previous {
                Some(good) => (
                    FeedPayload {
                        available: true,
                        reason: Some(reason),
                        fetched_at: Some(good.fetched_at.clone()),
                        stale: true,
                        feed: Some(good.feed.clone()),
                    },
                    Some(good),
                ),
                None => (FeedPayload::missing(reason), None),
            },
        };
        let payload = Arc::new(payload);
        *cache = Some(Cached { attempt: Instant::now(), payload: payload.clone(), good });
        payload
    }

    async fn fetch(&self) -> Result<Value, &'static str> {
        let Some((url, secret)) = &self.target else { return Err("not-configured") };
        let attempt = tokio::time::timeout(self.timeout, async {
            let mut response = self
                .client
                .get(url)
                .bearer_auth(secret)
                .header(reqwest::header::ACCEPT, "application/json")
                .send()
                .await?;
            let status = response.status();
            let mut body: Vec<u8> = Vec::new();
            while let Some(chunk) = response.chunk().await? {
                if body.len() + chunk.len() > MAX_FEED_BYTES {
                    return Ok((status, None));
                }
                body.extend_from_slice(&chunk);
            }
            Ok::<_, reqwest::Error>((status, Some(body)))
        })
        .await;
        let (status, body) = match attempt {
            Err(_) => return Err("timeout"),
            Ok(Err(error)) => return Err(if error.is_timeout() { "timeout" } else { "unreachable" }),
            Ok(Ok(answer)) => answer,
        };
        match status.as_u16() {
            401 | 403 => return Err("refused"),
            404 => return Err("not-enabled"),
            code if !(200..300).contains(&code) => return Err("http-error"),
            _ => {}
        }
        let body = body.ok_or("too-large")?;
        let value: Value = serde_json::from_slice(&body).map_err(|_| "bad-answer")?;
        if !value.is_object() || value.get("version").and_then(Value::as_u64) != Some(FEED_VERSION) {
            return Err("bad-answer");
        }
        Ok(value)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn env(pairs: &[(&str, &str)]) -> Env {
        pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect()
    }

    #[test]
    fn target_needs_both_the_address_and_the_key() {
        assert_eq!(feed_target(&env(&[])), None);
        assert_eq!(feed_target(&env(&[("MGMG_API_URL", "https://api.example.com/")])), None);
        assert_eq!(feed_target(&env(&[("HUB_FEED_SECRET", "k")])), None);
        assert_eq!(feed_target(&env(&[("MGMG_API_URL", "https://api.example.com"), ("HUB_FEED_SECRET", "  ")])), None);
        assert_eq!(
            feed_target(&env(&[("MGMG_API_URL", "https://api.example.com/"), ("HUB_FEED_SECRET", " k1 ")])),
            Some(("https://api.example.com/hub/feed".to_string(), "k1".to_string()))
        );
        assert_eq!(feed_target(&env(&[("MGMG_API_URL", "ftp://x"), ("HUB_FEED_SECRET", "k")])), None);
    }

    #[tokio::test]
    async fn the_health_word_names_the_state_without_fetching() {
        let off = FeedService::from_env(&env(&[]), Duration::from_millis(300), false);
        assert_eq!(off.health_word(), "not-configured");
        let on = FeedService::from_env(
            &env(&[("MGMG_API_URL", "http://127.0.0.1:9"), ("HUB_FEED_SECRET", "k")]),
            Duration::from_millis(300),
            false,
        );
        assert_eq!(on.health_word(), "not-checked", "asking the word never fetches");
        on.get().await;
        assert_eq!(on.health_word(), "unreachable");
    }

    #[tokio::test]
    async fn unconfigured_says_so_and_never_fetches() {
        let service = FeedService::from_env(&env(&[]), Duration::from_millis(200), false);
        assert!(!service.configured());
        let payload = service.get().await;
        assert!(!payload.available);
        assert_eq!(payload.reason, Some("not-configured"));
        let json = serde_json::to_value(payload.as_ref()).unwrap();
        assert_eq!(json, serde_json::json!({"available": false, "reason": "not-configured", "stale": false}));
    }
}
