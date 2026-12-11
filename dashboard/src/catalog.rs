//! The platform catalog, shared with the web pages: `catalog/platforms.json` is compiled into the
//! binary. The server only needs each platform's id, declared state, live probe and link specs;
//! the pages use the rest.

use std::sync::LazyLock;

use serde::{Deserialize, Serialize};

/// The catalog file, byte for byte. Served as `/api/platforms`.
pub const CATALOG_JSON: &str = include_str!("../catalog/platforms.json");

/// Text in every language the Hub speaks.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct L {
    pub uz: String,
    pub en: String,
    pub ru: String,
}

impl L {
    pub fn new(uz: &str, en: &str, ru: &str) -> Self {
        Self { uz: uz.into(), en: en.into(), ru: ru.into() }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Health {
    Operational,
    Attention,
    Offline,
    Planned,
}

/// How a platform's live state is read.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(tag = "kind", rename_all = "kebab-case")]
pub enum Probe {
    /// GET `{env}{path}`: `status: "ok"` or `ok: true` is up, `status: "degraded"` is degraded.
    Health { env: String, path: String },
    /// Data freshness of a source as OMAI's public `/health` reports it (`sap`, `1c`, `billz`).
    OmaiSource { source: String },
    /// A public Atlassian Statuspage summary.
    Statuspage { url: String },
}

/// A link the server can build from its own settings.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(tag = "kind", rename_all = "kebab-case")]
pub enum LinkSpec {
    EnvUrl { env: String, path: String, label: L },
    Telegram { env: String, label: L },
    Static { href: String, label: L },
}

#[derive(Debug, Clone, Deserialize)]
pub struct Platform {
    pub id: String,
    pub name: L,
    pub declared: Health,
    #[serde(default)]
    pub probe: Option<Probe>,
    #[serde(default)]
    pub links: Vec<LinkSpec>,
    /// GitHub `owner/repo` of the code, where there is one.
    #[serde(default)]
    pub repo: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct Catalog {
    #[serde(rename = "asOf")]
    pub as_of: String,
    pub platforms: Vec<Platform>,
}

static CATALOG: LazyLock<Catalog> =
    LazyLock::new(|| serde_json::from_str(CATALOG_JSON).expect("catalog/platforms.json matches the Platform type"));

/// The compiled-in catalog. Parsed once; its shape is checked by the tests below.
pub fn catalog() -> &'static Catalog {
    &CATALOG
}

#[cfg(test)]
mod tests {
    use std::collections::HashSet;

    use super::*;

    fn env_name(name: &str) -> bool {
        let mut chars = name.chars();
        chars.next().is_some_and(|c| c.is_ascii_uppercase())
            && chars.all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_')
    }

    #[test]
    fn parses_with_unique_ids() {
        let catalog = catalog();
        assert!(catalog.platforms.len() >= 30);
        assert_eq!(catalog.as_of.len(), 10);
        let ids: HashSet<_> = catalog.platforms.iter().map(|p| p.id.as_str()).collect();
        assert_eq!(ids.len(), catalog.platforms.len());
    }

    #[test]
    fn probes_and_links_are_well_formed() {
        for platform in &catalog().platforms {
            match &platform.probe {
                Some(Probe::Health { env, path }) => assert!(env_name(env) && path.starts_with('/'), "{}", platform.id),
                Some(Probe::OmaiSource { source }) => {
                    assert!(["sap", "1c", "billz"].contains(&source.as_str()), "{}", platform.id)
                }
                Some(Probe::Statuspage { url }) => assert!(url.starts_with("https://"), "{}", platform.id),
                None => {}
            }
            for link in &platform.links {
                match link {
                    LinkSpec::EnvUrl { env, path, .. } => {
                        assert!(env_name(env) && path.starts_with('/'), "{}", platform.id)
                    }
                    LinkSpec::Telegram { env, .. } => assert!(env_name(env), "{}", platform.id),
                    LinkSpec::Static { href, .. } => assert!(href.starts_with("https://"), "{}", platform.id),
                }
            }
        }
    }
}
