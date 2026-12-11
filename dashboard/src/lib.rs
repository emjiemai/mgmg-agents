//! EMJIEM Hub server: one small Rust binary that serves the Hub's pages, its API and an optional
//! sign-in gate. It stores nothing and writes nowhere; it only reads public health endpoints.

pub mod app;
pub mod assets;
pub mod catalog;
pub mod checks;
pub mod gate;
pub mod links;
pub mod status;

pub use app::{AppState, router};
