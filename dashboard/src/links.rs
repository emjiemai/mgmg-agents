//! Links the server builds from its own settings: Telegram bots, PULSE, QR pages, source code.
//! A link whose setting is missing is left out rather than shown broken.

use std::collections::BTreeMap;

use serde::Serialize;

use crate::catalog::{L, LinkSpec, Platform};
use crate::checks::{Env, base_url};

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ResolvedLink {
    pub label: L,
    pub href: String,
}

/// Telegram usernames: 5–32 characters, a letter first, then letters, digits or underscores.
fn telegram_username(raw: &str) -> Option<&str> {
    let name = raw.trim().trim_start_matches('@');
    let mut chars = name.chars();
    let first_ok = chars.next().is_some_and(|c| c.is_ascii_alphabetic());
    let rest_ok = chars.all(|c| c.is_ascii_alphanumeric() || c == '_');
    (first_ok && rest_ok && (5..=32).contains(&name.len())).then_some(name)
}

/// Platform id → its configured links, in catalog order.
pub fn resolve_links(env: &Env, platforms: &[Platform]) -> BTreeMap<String, Vec<ResolvedLink>> {
    let mut out = BTreeMap::new();
    for platform in platforms {
        let mut links = Vec::new();
        for spec in &platform.links {
            match spec {
                LinkSpec::Static { href, label } => {
                    links.push(ResolvedLink { label: label.clone(), href: href.clone() })
                }
                LinkSpec::EnvUrl { env: name, path, label } => {
                    if let Some(base) = base_url(env, name) {
                        let href = if path == "/" { format!("{base}/") } else { format!("{base}{path}") };
                        links.push(ResolvedLink { label: label.clone(), href });
                    }
                }
                LinkSpec::Telegram { env: name, label } => {
                    if let Some(username) = env.get(name).and_then(|v| telegram_username(v)) {
                        links.push(ResolvedLink { label: label.clone(), href: format!("https://t.me/{username}") });
                    }
                }
            }
        }
        if let Some(repo) = &platform.repo {
            links.push(ResolvedLink {
                label: L::new("Дастур коди", "Source code", "Исходный код"),
                href: format!("https://github.com/{repo}"),
            });
        }
        if !links.is_empty() {
            out.insert(platform.id.clone(), links);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::catalog::catalog;

    fn env(pairs: &[(&str, &str)]) -> Env {
        pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect()
    }

    #[test]
    fn validates_telegram_usernames() {
        assert_eq!(telegram_username("@ops_manager_bot"), Some("ops_manager_bot"));
        assert_eq!(telegram_username(" OmaiBot "), Some("OmaiBot"));
        assert_eq!(telegram_username("bot"), None);
        assert_eq!(telegram_username("1abcde"), None);
        assert_eq!(telegram_username("evil/../x"), None);
        assert_eq!(telegram_username("https://t.me/x"), None);
    }

    #[test]
    fn builds_only_configured_links() {
        let platforms = &catalog().platforms;
        let none = resolve_links(&Env::new(), platforms);
        // Without settings only static links and source code remain.
        for links in none.values() {
            assert!(links.iter().all(|l| l.href.starts_with("https://")));
        }
        let mgmg_repo = none.get("mgmg").and_then(|l| l.iter().find(|l| l.label.en == "Source code"));
        assert!(mgmg_repo.is_some_and(|l| l.href.starts_with("https://github.com/")));

        let set = resolve_links(
            &env(&[("MGMG_API_URL", "https://mgmg.example.com/"), ("OPS_BOT_USERNAME", "@OpsBot_1")]),
            platforms,
        );
        let pulse = set.get("pulse").expect("pulse link");
        assert!(pulse.iter().any(|l| l.href.starts_with("https://mgmg.example.com/")));
        let ops = set.get("ops-bot").expect("ops bot link");
        assert!(ops.iter().any(|l| l.href == "https://t.me/OpsBot_1"));
    }
}
