//! EMJIEM Hub server: one small Rust binary that serves the Hub's pages, its API and an optional
//! sign-in gate. It stores nothing and writes nowhere; it reads public health endpoints and, with a shared
//! key, the Command Center's own counts and times (`/hub/feed`) and each person's own window (`/hub/me`).

pub mod app;
pub mod assets;
pub mod catalog;
pub mod checks;
pub mod feed;
pub mod gate;
pub mod links;
pub mod me;
pub mod status;

pub use app::{AppState, router};
