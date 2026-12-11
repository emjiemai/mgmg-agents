//! Optional sign-in for the whole Hub (HTTP Basic), on when both `HUB_USERNAME` and `HUB_PASSWORD`
//! are set. Credentials are compared as SHA-256 digests in constant time, so neither their length
//! nor their content leaks through timing.

use base64::Engine as _;
use base64::engine::general_purpose::STANDARD;
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

use crate::checks::Env;

pub const REALM: &str = "Basic realm=\"EMJIEM Hub\", charset=\"UTF-8\"";

pub struct Gate {
    user: [u8; 32],
    pass: [u8; 32],
}

fn digest(text: &str) -> [u8; 32] {
    Sha256::digest(text.as_bytes()).into()
}

/// What the settings say about the gate.
#[derive(Debug, PartialEq, Eq)]
pub enum GateConfig {
    Off,
    On,
    /// Only one of the two values is set: the server refuses to start rather than run unprotected.
    Incomplete,
}

pub fn gate_config(env: &Env) -> GateConfig {
    let set = |name: &str| env.get(name).is_some_and(|v| !v.is_empty());
    match (set("HUB_USERNAME"), set("HUB_PASSWORD")) {
        (true, true) => GateConfig::On,
        (false, false) => GateConfig::Off,
        _ => GateConfig::Incomplete,
    }
}

impl Gate {
    pub fn from_env(env: &Env) -> Option<Self> {
        if gate_config(env) != GateConfig::On {
            return None;
        }
        Some(Self { user: digest(&env["HUB_USERNAME"]), pass: digest(&env["HUB_PASSWORD"]) })
    }

    /// Does this `Authorization` header carry the right username and password?
    pub fn allows(&self, authorization: Option<&str>) -> bool {
        let Some(value) = authorization else { return false };
        let Some((scheme, encoded)) = value.trim().split_once(' ') else { return false };
        if !scheme.eq_ignore_ascii_case("basic") {
            return false;
        }
        let Ok(decoded) = STANDARD.decode(encoded.trim()) else { return false };
        let Ok(text) = String::from_utf8(decoded) else { return false };
        let Some((user, pass)) = text.split_once(':') else { return false };
        let user_ok = digest(user).ct_eq(&self.user);
        let pass_ok = digest(pass).ct_eq(&self.pass);
        (user_ok & pass_ok).into()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn env(pairs: &[(&str, &str)]) -> Env {
        pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect()
    }

    fn basic(user: &str, pass: &str) -> String {
        format!("Basic {}", STANDARD.encode(format!("{user}:{pass}")))
    }

    #[test]
    fn needs_both_values() {
        assert_eq!(gate_config(&env(&[])), GateConfig::Off);
        assert_eq!(gate_config(&env(&[("HUB_USERNAME", "a")])), GateConfig::Incomplete);
        assert_eq!(gate_config(&env(&[("HUB_USERNAME", "a"), ("HUB_PASSWORD", "")])), GateConfig::Incomplete);
        assert_eq!(gate_config(&env(&[("HUB_USERNAME", "a"), ("HUB_PASSWORD", "b")])), GateConfig::On);
        assert!(Gate::from_env(&env(&[("HUB_USERNAME", "a")])).is_none());
    }

    #[test]
    fn checks_credentials() {
        let gate = Gate::from_env(&env(&[("HUB_USERNAME", "boss"), ("HUB_PASSWORD", "p:a:ss")])).unwrap();
        assert!(gate.allows(Some(&basic("boss", "p:a:ss"))));
        assert!(gate.allows(Some(&basic("boss", "p:a:ss").replace("Basic", "basic"))));
        assert!(!gate.allows(Some(&basic("boss", "wrong"))));
        assert!(!gate.allows(Some(&basic("Boss", "p:a:ss"))));
        assert!(!gate.allows(None));
        assert!(!gate.allows(Some("Bearer abc")));
        assert!(!gate.allows(Some("Basic !!!not-base64")));
    }
}
